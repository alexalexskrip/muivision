"""Работа с FFmpeg/FFprobe: анализ файла, кадр-превью, адаптивный поток HLS."""

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from django.conf import settings


class MediaError(Exception):
    """Файл не является видео или FFmpeg завершился с ошибкой. Сообщение — для пользователя."""


@dataclass
class ProbeResult:
    duration: float
    width: int
    height: int
    video_codec: str
    has_audio: bool


@dataclass
class Rendition:
    height: int
    video_bitrate: str
    audio_bitrate: str

    @property
    def name(self):
        return f'{self.height}p'


def _run(cmd, timeout=None):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise MediaError(f'Не найден {cmd[0]}. Установите FFmpeg или укажите путь в FFMPEG_BINARY.') from exc


def probe(path: Path) -> ProbeResult:
    proc = _run([settings.FFPROBE_BINARY, '-v', 'error', '-print_format', 'json',
                 '-show_format', '-show_streams', str(path)], timeout=120)
    if proc.returncode != 0:
        raise MediaError('Файл повреждён или не является видео.')
    data = json.loads(proc.stdout or '{}')
    streams = data.get('streams', [])
    video = next((s for s in streams if s.get('codec_type') == 'video'
                  and s.get('disposition', {}).get('attached_pic') != 1), None)
    if video is None:
        raise MediaError('В файле нет видеодорожки.')
    try:
        duration = float(data.get('format', {}).get('duration') or video.get('duration') or 0)
    except ValueError:
        duration = 0
    if duration <= 0:
        raise MediaError('Не удалось определить длительность видео.')
    width, height = int(video.get('width') or 0), int(video.get('height') or 0)
    # Поворот с телефона: меняем стороны местами
    rotation = abs(int(float((video.get('tags') or {}).get('rotate', 0) or 0)))
    for side in video.get('side_data_list', []) or []:
        if 'rotation' in side:
            rotation = abs(int(side['rotation']))
    if rotation in (90, 270):
        width, height = height, width
    return ProbeResult(
        duration=duration, width=width, height=height,
        video_codec=video.get('codec_name', ''),
        has_audio=any(s.get('codec_type') == 'audio' for s in streams),
    )


def make_thumbnail(src: Path, out: Path, duration: float):
    """Кадр на 10 % длительности (но не дальше 30 с), ширина 1280."""
    out.parent.mkdir(parents=True, exist_ok=True)
    at = max(0.0, min(duration * 0.1, 30.0))
    proc = _run([settings.FFMPEG_BINARY, '-y', '-v', 'error', '-ss', f'{at:.2f}', '-i', str(src),
                 '-frames:v', '1', '-vf', 'scale=1280:-2', '-q:v', '3', str(out)], timeout=120)
    if proc.returncode != 0 or not out.exists():
        raise MediaError('Не удалось создать превью.')


def pick_renditions(source_height: int) -> list[Rendition]:
    """Качества не выше исходного; для маленьких видео — одно качество по исходной высоте."""
    all_renditions = [Rendition(*r) for r in settings.HLS_RENDITIONS]
    chosen = [r for r in all_renditions if r.height <= source_height]
    if not chosen:
        h = max(2, source_height - source_height % 2)
        first = all_renditions[0]
        chosen = [Rendition(h, first.video_bitrate, first.audio_bitrate)]
    return chosen


def _bits(rate: str) -> int:
    rate = rate.lower()
    mult = 1_000_000 if rate.endswith('m') else 1000 if rate.endswith('k') else 1
    return int(float(rate.rstrip('mk')) * mult)


def transcode_hls(src: Path, out_dir: Path, info: ProbeResult,
                  on_progress: Callable[[float, str], None] | None = None) -> Path:
    """Нарезает HLS по каждому качеству и пишет master.m3u8. Возвращает путь к мастер-плейлисту.

    on_progress(доля 0..1, имя текущего качества) вызывается по мере обработки.
    """
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    renditions = pick_renditions(info.height)
    seg = settings.HLS_SEGMENT_SECONDS

    for index, r in enumerate(renditions):
        rdir = out_dir / r.name
        rdir.mkdir()
        cmd = [
            settings.FFMPEG_BINARY, '-y', '-v', 'error', '-nostats', '-progress', 'pipe:1',
            '-i', str(src),
            '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', f'scale=-2:{r.height}',
            '-c:v', 'libx264', '-preset', 'veryfast', '-profile:v', 'main', '-pix_fmt', 'yuv420p',
            '-crf', '23', '-maxrate', r.video_bitrate, '-bufsize', f'{_bits(r.video_bitrate) * 2 // 1000}k',
            '-force_key_frames', f'expr:gte(t,n_forced*{seg})',
            '-c:a', 'aac', '-b:a', r.audio_bitrate, '-ac', '2',
            '-f', 'hls', '-hls_time', str(seg), '-hls_playlist_type', 'vod',
            '-hls_segment_filename', str(rdir / 'seg_%05d.ts'),
            str(rdir / 'index.m3u8'),
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding='utf-8', errors='replace')
        for line in proc.stdout:  # формат -progress: key=value
            key, _, value = line.strip().partition('=')
            if key == 'out_time_us' and value.isdigit() and on_progress:
                done = min(1.0, int(value) / 1_000_000 / info.duration)
                on_progress((index + done) / len(renditions), r.name)
        stderr = proc.stderr.read()
        if proc.wait() != 0:
            raise MediaError(f'Ошибка перекодирования ({r.name}): {stderr.strip()[-300:]}')

    lines = ['#EXTM3U', '#EXT-X-VERSION:3']
    for r in renditions:
        width = round(info.width * r.height / info.height / 2) * 2 if info.height else 0
        bandwidth = _bits(r.video_bitrate) + _bits(r.audio_bitrate)
        lines.append(f'#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},RESOLUTION={width}x{r.height},NAME="{r.name}"')
        lines.append(f'{r.name}/index.m3u8')
    master = out_dir / 'master.m3u8'
    master.write_bytes(('\n'.join(lines) + '\n').encode('utf-8'))  # LF и на Windows
    if on_progress:
        on_progress(1.0, 'готово')
    return master
