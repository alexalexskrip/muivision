"""Форматы субтитров: WebVTT и SRT — чтение и запись."""

import re

MAX_SEGMENTS = 10_000
MAX_TEXT = 500

_TS = r'(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})'
_CUE_TIME = re.compile(rf'^\s*{_TS}\s*-->\s*{_TS}')
_VOICE = re.compile(r'^<v(?:\.[\w.-]+)?\s+([^>]+)>')
_TAG = re.compile(r'</?[^>]+>')


class SubtitleFormatError(ValueError):
    pass


def timestamp(seconds: float, sep='.') -> str:
    seconds = max(0.0, float(seconds))
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f'{h:02}:{m:02}:{s:02}{sep}{ms:03}'


def _clean_segments(segments):
    for seg in segments or []:
        text = '\n'.join(' '.join(line.split()) for line in str(seg.get('text', '')).splitlines())
        text = '\n'.join(line for line in text.splitlines() if line)
        try:
            start, end = float(seg['start']), float(seg['end'])
        except (KeyError, TypeError, ValueError):
            continue
        if text and end > start:
            yield start, end, text.replace('-->', '→'), seg.get('speaker')


def segments_to_vtt(segments) -> str:
    """[{start, end, text, speaker?}] → документ WebVTT. Пустые и некорректные сегменты пропускаются."""
    lines = ['WEBVTT', '']
    for n, (start, end, text, speaker) in enumerate(_clean_segments(segments), 1):
        if speaker:
            text = f'<v {speaker}>{text}'
        lines += [str(n), f'{timestamp(start)} --> {timestamp(end)}', text, '']
    return '\n'.join(lines)


def segments_to_srt(segments) -> str:
    lines = []
    for n, (start, end, text, speaker) in enumerate(_clean_segments(segments), 1):
        if speaker:
            text = f'{speaker}: {text}'
        lines += [str(n), f'{timestamp(start, ",")} --> {timestamp(end, ",")}', text, '']
    return '\n'.join(lines)


def segments_to_text(segments) -> str:
    """Расшифровка: абзац на каждую реплику, с таймкодом."""
    out = []
    for start, _end, text, speaker in _clean_segments(segments):
        mm, ss = divmod(int(start), 60)
        hh, mm = divmod(mm, 60)
        stamp = f'{hh}:{mm:02}:{ss:02}' if hh else f'{mm}:{ss:02}'
        out.append(f'[{stamp}] {speaker + ": " if speaker else ""}{text.replace(chr(10), " ")}')
    return '\n'.join(out) + '\n'


def _seconds(h, m, s, frac):
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(frac.ljust(3, '0')) / 1000


def parse(text: str):
    """WebVTT или SRT → сегменты. Блоки NOTE/STYLE/REGION пропускаются, разметка снимается."""
    text = text.lstrip('﻿').replace('\r\n', '\n').replace('\r', '\n')
    blocks = re.split(r'\n\s*\n', text.strip())
    if not blocks or not blocks[0].strip():
        raise SubtitleFormatError('Файл субтитров пуст.')
    segments = []
    for block in blocks:
        lines = block.split('\n')
        if lines[0].startswith(('WEBVTT', 'NOTE', 'STYLE', 'REGION')):
            continue
        # строка таймкода — первая или вторая (после номера/идентификатора реплики)
        idx = next((i for i, line in enumerate(lines[:2]) if '-->' in line), None)
        if idx is None:
            continue
        m = _CUE_TIME.match(lines[idx])
        if not m:
            raise SubtitleFormatError(f'Неверный таймкод: «{lines[idx].strip()[:60]}».')
        start, end = _seconds(*m.groups()[:4]), _seconds(*m.groups()[4:])
        body = [line.strip() for line in lines[idx + 1:] if line.strip()]
        if not body:
            continue
        speaker = None
        voice = _VOICE.match(body[0])
        if voice:
            speaker = voice.group(1).strip()
        cue_text = '\n'.join(_TAG.sub('', line) for line in body).strip()
        if end <= start:
            raise SubtitleFormatError(f'Реплика «{cue_text[:40]}»: конец раньше начала ({timestamp(start)}).')
        seg = {'start': round(start, 3), 'end': round(end, 3), 'text': cue_text[:MAX_TEXT]}
        if speaker:
            seg['speaker'] = speaker[:50]
        segments.append(seg)
        if len(segments) > MAX_SEGMENTS:
            raise SubtitleFormatError(f'Слишком много реплик (больше {MAX_SEGMENTS}).')
    if not segments:
        raise SubtitleFormatError('В файле не найдено ни одной реплики с таймкодом.')
    segments.sort(key=lambda s: s['start'])
    return segments
