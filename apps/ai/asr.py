"""Автоматическое распознавание речи: звук → сегменты с таймкодами → субтитры.

Движок задаётся настройкой ASR_ENGINE:
  whisper — faster-whisper (CTranslate2, работает на CPU, модель WHISPER_MODEL);
  stub    — заглушка без модели для тестов и машин без ресурсов.
"""

import math
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from apps.videos.processing.ffmpeg import MediaError

MAX_LINE = 42        # символов в строке субтитра (рекомендация для читаемости)
MAX_LINES = 2        # строк на экране одновременно
MIN_CUE = 1.0        # с — короче реплика не успевает прочитаться


@dataclass
class AsrResult:
    language: str
    duration: float
    segments: list = field(default_factory=list)
    model_version: str = ''

    @property
    def transcript(self):
        return ' '.join(s['text'] for s in self.segments)

    @property
    def confidence(self):
        """Средняя уверенность, взвешенная по длительности сегментов (0…1)."""
        total = sum(s['end'] - s['start'] for s in self.segments if 'confidence' in s)
        if not total:
            return None
        weighted = sum(s['confidence'] * (s['end'] - s['start']) for s in self.segments if 'confidence' in s)
        return round(weighted / total, 3)


# ---------- Звук ----------

def extract_audio(src: Path, dst: Path):
    """Звуковая дорожка → WAV 16 кГц моно (формат, на котором обучен Whisper)."""
    cmd = [settings.FFMPEG_BINARY, '-y', '-loglevel', 'error', '-i', str(src),
           '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(dst)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size <= 44:
        raise MediaError('Не удалось извлечь звук из видео.')


# ---------- Движки ----------

class StubEngine:
    """Детерминированная заглушка: одна фраза на каждые 4 секунды звука."""

    version = 'stub'

    def transcribe(self, wav: Path, language, duration, on_progress):
        segments, t, n = [], 0.0, 1
        while t + 1 < duration:
            end = min(duration, t + 3.5)
            segments.append({'start': round(t, 2), 'end': round(end, 2),
                             'text': f'Фраза номер {n}.', 'confidence': 0.9})
            on_progress(end / duration)
            t += 4
            n += 1
        return AsrResult(language or 'ru', duration, segments, self.version)


class WhisperEngine:
    """faster-whisper. Модель загружается один раз на процесс (≈0,5 ГБ для small)."""

    _model = None
    _lock = threading.Lock()       # одна модель на процесс
    _busy = threading.Lock()       # одно распознавание за раз — модель и так грузит все ядра

    @property
    def version(self):
        return f'faster-whisper/{settings.WHISPER_MODEL}'

    def model(self):
        with self._lock:
            if WhisperEngine._model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise MediaError('Распознавание речи недоступно: не установлен пакет faster-whisper.') from exc
                compute = 'int8' if settings.WHISPER_DEVICE == 'cpu' else 'float16'
                WhisperEngine._model = WhisperModel(settings.WHISPER_MODEL, device=settings.WHISPER_DEVICE,
                                                    compute_type=compute)
            return WhisperEngine._model

    @staticmethod
    def load_wav(wav: Path):
        """WAV 16 кГц моно → float32 [-1, 1]. Читаем сами: декодер faster-whisper (PyAV) не нужен."""
        import wave

        import numpy as np
        with wave.open(str(wav), 'rb') as w:
            if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != 16000:
                raise MediaError('Неожиданный формат звука для распознавания.')
            frames = w.readframes(w.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0

    def transcribe(self, wav: Path, language, duration, on_progress):
        model = self.model()
        audio = self.load_wav(wav)
        with self._busy:
            segments_iter, info = model.transcribe(
                audio, language=language or None, beam_size=5,
                vad_filter=True,                       # пропуск тишины — меньше «галлюцинаций»
                vad_parameters={'min_silence_duration_ms': 500},
                condition_on_previous_text=False,      # не тянуть ошибку в следующие фразы
                word_timestamps=True,
            )
            total = info.duration or duration or 1
            segments = []
            for seg in segments_iter:                  # генератор: распознавание идёт по мере чтения
                text = seg.text.strip()
                if text and seg.no_speech_prob < 0.8:
                    # avg_logprob общий на 30-секундное окно, поэтому уверенность фразы — по её словам
                    probs = [w.probability for w in (seg.words or [])]
                    conf = sum(probs) / len(probs) if probs else math.exp(seg.avg_logprob)
                    segments.append({
                        'start': round(seg.start, 2), 'end': round(seg.end, 2), 'text': text,
                        'confidence': round(min(1.0, conf), 3),
                        'words': [{'start': round(w.start, 2), 'end': round(w.end, 2), 'word': w.word.strip()}
                                  for w in (seg.words or [])],
                    })
                on_progress(min(1.0, seg.end / total))
        return AsrResult(info.language, total, segments, self.version)


ENGINES = {'whisper': WhisperEngine, 'stub': StubEngine}


def get_engine():
    try:
        return ENGINES[settings.ASR_ENGINE]()
    except KeyError:
        raise MediaError(f'Неизвестный движок распознавания: {settings.ASR_ENGINE}') from None


# ---------- Постобработка: удобочитаемые субтитры ----------

def wrap(text, width=MAX_LINE):
    """Жадный перенос по словам."""
    lines, cur = [], ''
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > width:
            lines.append(cur)
            cur = word
        else:
            cur = f'{cur} {word}' if cur else word
    if cur:
        lines.append(cur)
    return lines


def balance(text, width=MAX_LINE):
    """Реплика в 1–2 строки примерно равной длины (без «висящего» слова на второй строке)."""
    words = text.split()
    text = ' '.join(words)
    if len(text) <= width or len(words) < 2:
        return text
    best = None
    for i in range(1, len(words)):
        a, b = ' '.join(words[:i]), ' '.join(words[i:])
        if len(a) <= width and len(b) <= width:
            score = abs(len(a) - len(b))
            if best is None or score < best[0]:
                best = (score, f'{a}\n{b}')
    return best[1] if best else '\n'.join(wrap(text, width))


def split_for_screen(segments):
    """Длинные сегменты делятся на реплики не больше 2 строк по 42 символа.

    Если у сегмента есть таймкоды слов — граница реплики берётся по ним, иначе время делится
    пропорционально числу символов.
    """
    out = []
    for seg in segments:
        lines = wrap(seg['text'])
        if len(lines) <= MAX_LINES:
            out.append({**seg, 'text': balance(seg['text'])})
            continue
        # группы слов не длиннее двух строк, внутри группы — сбалансированный перенос
        groups, cur = [], []
        for line in lines:
            cur.append(line)
            if len(cur) == MAX_LINES:
                groups.append(' '.join(cur))
                cur = []
        if cur:
            groups.append(' '.join(cur))
        chunks = [balance(g) for g in groups]
        words = seg.get('words') or []
        start, total_chars = seg['start'], sum(len(c) for c in chunks)
        used_words = 0
        for i, chunk in enumerate(chunks):
            n_words = len(chunk.split())
            if i == len(chunks) - 1:
                end = seg['end']
            elif len(words) >= used_words + n_words:
                end = words[used_words + n_words - 1]['end']
            else:
                end = start + (seg['end'] - seg['start']) * len(chunk) / total_chars
            end = max(end, start + min(MIN_CUE, seg['end'] - start))
            piece = {k: v for k, v in seg.items() if k != 'words'}
            piece.update(start=round(start, 2), end=round(min(end, seg['end']), 2), text=chunk)
            if words:
                piece['words'] = words[used_words:used_words + n_words]
            out.append(piece)
            used_words += n_words
            start = piece['end']
    return [s for s in out if s['end'] > s['start']]


# ---------- Точка входа ----------

def transcribe_video(src: Path, duration: float, language=None, on_progress=lambda f: None) -> AsrResult:
    engine = get_engine()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='asr-') as tmp:
        wav = Path(tmp) / 'audio.wav'
        extract_audio(src, wav)
        result = engine.transcribe(wav, language, duration, on_progress)
    result.segments = split_for_screen(result.segments)
    result.elapsed = round(time.monotonic() - started, 1)
    return result
