"""Перевод русского текста в последовательность глоссов РЖЯ.

Глосс — запись жеста словом русского языка заглавными буквами (ЛЕКЦИЯ, ПОНИМАТЬ).
Это упрощённая модель грамматики РЖЯ, достаточная для жестового сопровождения лекций,
а не полноценный перевод. Правила:

1. Слова приводятся к начальной форме (pymorphy3): у жестов нет падежей и спряжений.
2. Опускаются служебные слова, которых нет в РЖЯ: большинство предлогов и союзов,
   частицы, связка «быть» в настоящем времени.
3. Время глагола выражается отдельным жестом-маркером: БЫЛО после глагола прошедшего
   времени, БУДЕТ перед глаголом будущего (по одному маркеру на предложение).
4. Отрицание НЕ сохраняется перед словом, к которому относится.
5. В вопросе вопросительное слово переносится в конец предложения (КТО, ЧТО, ГДЕ…).
6. Слова, которых нет в словаре жестов, имена собственные и латиница передаются
   дактилем (побуквенно); числа — числовыми жестами.
7. Устойчивые сочетания словаря («база данных», «потому что») ищутся раньше отдельных слов.

Тайминг: жест начинается вместе с произнесённым словом (пословные таймкоды Whisper),
а если жесты не успевают — реплика ускоряется в пределах окна до следующей реплики.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*|\d+(?:[.,]\d+)?|[.!?…]+")
SENTENCE_END = re.compile(r'^[.!?…]+$')

# Предлоги и союзы, у которых в РЖЯ есть самостоятельный жест (остальные опускаются).
KEEP_FUNCTION = {'без', 'для', 'после', 'до', 'против', 'вместо', 'кроме', 'через', 'около',
                 'но', 'или', 'если', 'потому', 'поэтому', 'чтобы', 'когда', 'пока', 'тоже', 'также',
                 'только', 'уже', 'ещё', 'еще', 'даже', 'вот'}
NEGATION = {'не', 'ни'}
QUESTION_WORDS = {'кто', 'что', 'где', 'куда', 'откуда', 'когда', 'почему', 'зачем', 'как',
                  'сколько', 'какой', 'чей', 'который'}
PROPER = {'Name', 'Surn', 'Patr', 'Geox', 'Orgn', 'Trad'}
SKIP_POS = {'PREP', 'CONJ', 'PRCL', 'PNCT'}

MARKER_PAST, MARKER_FUTURE, MARKER_NEG = 'БЫЛО', 'БУДЕТ', 'НЕ'

# Длительности (с) при отсутствии данных в словаре
DEFAULT_SIGN = 0.7
LETTER = 0.13          # одна буква дактиля
FINGERSPELL_EXTRA = 0.3
NUMBER = 0.6
MARKER = 0.5
MAX_SPEEDUP = 2.0      # быстрее жесты становятся нечитаемыми — тогда допускаем сдвиг
GAP = 0.04


@lru_cache(maxsize=1)
def morph():
    import pymorphy3
    return pymorphy3.MorphAnalyzer()


# ---------- Словарь ----------

@dataclass
class Dictionary:
    """Индекс словаря жестов: начальная форма / синоним → (глосс, длительность)."""

    entries: dict = field(default_factory=dict)
    phrases: dict = field(default_factory=dict)   # кортеж лемм → (глосс, длительность)
    max_phrase: int = 1

    @classmethod
    def from_db(cls):
        from .models import Gesture
        return cls.from_rows(Gesture.objects.values_list('gloss', 'lemma', 'synonyms', 'duration_ms'))

    @classmethod
    def from_rows(cls, rows):
        d = cls()
        for gloss, lemma, synonyms, duration_ms in rows:
            value = (gloss, (duration_ms or DEFAULT_SIGN * 1000) / 1000)
            keys = [lemma, gloss.lower().replace('-', ' ')] + [s for s in (synonyms or '').split(',')]
            for key in keys:
                key = ' '.join(key.lower().replace('ё', 'е').split())
                if not key:
                    continue
                words = tuple(key.split())
                if len(words) > 1:
                    d.phrases.setdefault(words, value)
                    d.max_phrase = max(d.max_phrase, len(words))
                else:
                    d.entries.setdefault(key, value)
        return d

    def lookup(self, *keys):
        for key in keys:
            if key and key.replace('ё', 'е') in self.entries:
                return self.entries[key.replace('ё', 'е')]
        return None


# ---------- Разбор ----------

@dataclass
class Token:
    text: str
    start: float
    end: float
    lemma: str = ''
    pos: str = ''
    tags: frozenset = frozenset()
    sentence_end: str = ''   # знак конца предложения после слова

    @property
    def lower(self):
        return self.text.lower().replace('ё', 'е')


def tokenize(segment):
    """Слова реплики с таймкодами: пословные от Whisper или пропорционально длине слова."""
    text = segment.get('text', '')
    raw = WORD_RE.findall(text)
    start, end = float(segment['start']), float(segment['end'])
    words = [w for w in raw if not SENTENCE_END.match(w)]
    timed = [w for w in segment.get('words') or [] if WORD_RE.search(w.get('word', ''))]
    tokens = []
    if timed and len(timed) == len(words):
        for w, (s, e) in zip(words, ((float(t['start']), float(t['end'])) for t in timed)):
            tokens.append(Token(w, s, e))
    else:
        total = sum(len(w) for w in words) or 1
        t = start
        for w in words:
            dur = (end - start) * len(w) / total
            tokens.append(Token(w, round(t, 3), round(t + dur, 3)))
            t += dur
    # знаки конца предложения привязываем к предыдущему слову
    i = -1
    for item in raw:
        if SENTENCE_END.match(item):
            if i >= 0:
                tokens[i].sentence_end = item[-1]
        else:
            i += 1
    if tokens and not tokens[-1].sentence_end and re.search(r'[.!?…]\s*$', text):
        tokens[-1].sentence_end = text.strip()[-1]
    return tokens


def analyze(token: Token):
    if token.text[0].isdigit():
        token.pos, token.lemma = 'NUMB', token.text
        return token
    if re.fullmatch(r'[A-Za-z-]+', token.text):
        token.pos, token.lemma = 'LATN', token.text
        return token
    p = morph().parse(token.text)[0]
    token.lemma = p.normal_form.replace('ё', 'е')
    token.pos = str(p.tag.POS or '')  # у pymorphy3 это не строка, а граммема со строгим сравнением
    token.tags = frozenset(str(p.tag).replace(' ', ',').split(','))
    return token


def sentences(tokens):
    cur = []
    for t in tokens:
        cur.append(t)
        if t.sentence_end:
            yield cur, t.sentence_end == '?'
            cur = []
    if cur:
        yield cur, False


# ---------- Перевод ----------

def make(kind, gloss, tokens, duration, **extra):
    return {'gloss': gloss, 'kind': kind, 'word': ' '.join(t.text for t in tokens),
            'src_start': tokens[0].start if tokens else None, 'duration': round(duration, 3), **extra}


def fingerspell(token, proper=False):
    """Дактиль: имя собственное и латиница — как написано, остальное — в начальной форме."""
    letters = (token.text if proper or not token.lemma else token.lemma).upper()
    return make('fingerspell', letters, [token], FINGERSPELL_EXTRA + LETTER * len(letters),
                fingerspell=True, alphabet='lat' if token.pos == 'LATN' else 'ru', lemma=token.lemma)


def translate_sentence(tokens, is_question, dictionary: Dictionary, stats: Counter, unknown: Counter):
    out = []
    i = 0
    tense = None
    neg_pending = []
    while i < len(tokens):
        t = tokens[i]
        # устойчивые сочетания словаря
        matched = False
        for n in range(min(dictionary.max_phrase, len(tokens) - i), 1, -1):
            key = tuple(x.lemma or x.lower for x in tokens[i:i + n])
            key_surface = tuple(x.lower for x in tokens[i:i + n])
            hit = dictionary.phrases.get(key) or dictionary.phrases.get(key_surface)
            if hit:
                out.append(make('sign', hit[0], tokens[i:i + n], hit[1], lemma=hit[0].lower()))
                stats['content'] += 1
                stats['known'] += 1
                i += n
                matched = True
                break
        if matched:
            continue
        i += 1

        if t.pos == 'NUMB':
            out.append(make('number', t.text, [t], NUMBER, number=True))
            continue
        if t.lower in NEGATION:
            neg_pending = [make('marker', MARKER_NEG, [t], MARKER)]
            continue
        if t.lemma == 'быть':
            if 'past' in t.tags:
                tense = tense or 'past'
            elif 'futr' in t.tags:
                tense = tense or 'future'
            neg_pending = []  # «не было» → НЕТ-БЫЛО передаём просто как отрицание ниже
            continue
        if is_question and t.lower in QUESTION_WORDS:
            t.lemma, t.pos = t.lower, 'NPRO'  # «что» в вопросе — не союз
        hit = dictionary.lookup(t.lower, t.lemma)
        if t.pos in SKIP_POS and not hit and t.lower not in KEEP_FUNCTION:
            continue
        if t.pos in SKIP_POS and t.lower in KEEP_FUNCTION and not hit:
            hit = (t.lower.upper(), DEFAULT_SIGN)  # служебный жест без записи в словаре
        stats['content'] += 1

        if hit:
            stats['known'] += 1
            sign = make('sign', hit[0], [t], hit[1], lemma=t.lemma)
        else:
            stats['fingerspelled'] += 1
            proper = bool(PROPER & t.tags) or t.pos == 'LATN'
            if not proper:
                unknown[t.lemma] += 1
            sign = fingerspell(t, proper)

        if t.pos in ('VERB', 'INFN'):
            if 'past' in t.tags:
                tense = tense or 'past'
                sign['tense'] = 'past'
            elif 'futr' in t.tags and 'perf' in t.tags:
                tense = tense or 'future'
                sign['tense'] = 'future'
        out.extend(neg_pending)
        neg_pending = []
        out.append(sign)

    # маркер времени — один на предложение
    if tense == 'past':
        idx = next((k for k, g in enumerate(out) if g.get('tense') == 'past'), len(out) - 1)
        src = out[idx] if out else None
        out.insert(idx + 1, {**make('marker', MARKER_PAST, [], MARKER), 'src_start': src['src_start'] if src else None})
    elif tense == 'future':
        idx = next((k for k, g in enumerate(out) if g.get('tense') == 'future'), 0)
        src = out[idx] if out else None
        out.insert(idx, {**make('marker', MARKER_FUTURE, [], MARKER), 'src_start': src['src_start'] if src else None})

    # вопросительное слово — в конец
    if is_question:
        q = [g for g in out if g['kind'] in ('sign', 'fingerspell') and g.get('lemma') in QUESTION_WORDS]
        if q and q[-1] is not out[-1]:
            out = [g for g in out if g is not q[0]] + [q[0]]
            out[-1]['moved'] = True
    for g in out:
        g.pop('tense', None)
        if is_question:
            g['q'] = True  # немануальный маркер: аватар поднимает брови на всём вопросе
    return out


def schedule(glosses, window_start, window_end):
    """Расставляет жесты во времени: старт — вместе со словом, без наложений, в пределах окна."""
    if not glosses:
        return [], 1.0
    total = sum(g['duration'] for g in glosses) + GAP * (len(glosses) - 1)
    available = max(0.2, window_end - window_start)
    speed = min(MAX_SPEEDUP, max(1.0, total / available))
    t = window_start
    for g in glosses:
        dur = g['duration'] / speed
        target = g['src_start'] if g['src_start'] is not None else t
        start = max(t, target)
        # не уходим за окно, если можно начать раньше (жест «догоняет» речь)
        latest = window_end - dur
        if start > latest:
            start = max(t, latest)
        g['start'] = round(start, 3)
        g['end'] = round(start + dur, 3)
        t = g['end'] + GAP / speed
    return glosses, speed


def translate_segment(seg, dictionary: Dictionary, stats: Counter, unknown: Counter):
    """Одна реплика по правилам → глоссы без расстановки во времени."""
    tokens = [analyze(t) for t in tokenize(seg)]
    stats['words'] += len(tokens)
    glosses = []
    for sent, is_q in sentences(tokens):
        glosses += translate_sentence(sent, is_q, dictionary, stats, unknown)
    return glosses


def translate_segments(segments, dictionary: Dictionary):
    """Сегменты субтитров → глоссы с таймкодами и метрики перевода (по правилам)."""
    stats, unknown = Counter(), Counter()
    per_segment = [translate_segment(seg, dictionary, stats, unknown) for seg in segments]
    return finalize(segments, per_segment, stats, unknown)


def finalize(segments, per_segment, stats: Counter, unknown: Counter):
    """Расставляет глоссы реплик во времени и считает метрики перевода."""
    result, speedups, lags = [], [], []
    for n, seg in enumerate(segments):
        glosses = per_segment[n]
        window_end = float(segments[n + 1]['start']) if n + 1 < len(segments) else float(seg['end']) + 1.0
        window_end = max(window_end, float(seg['end']))
        glosses, speed = schedule(glosses, float(seg['start']), window_end)
        speedups.append(speed)
        for g in glosses:
            if g['src_start'] is not None:
                lags.append(g['start'] - g['src_start'])
            g['segment'] = n
            del g['src_start']
            del g['duration']
            if g['kind'] != 'fingerspell':
                g.setdefault('fingerspell', False)
        result += glosses
    content = stats['content'] or 1
    metrics = {
        'words': stats['words'], 'glosses': len(result),
        'coverage': round(stats['known'] / content, 3),
        'fingerspelled': stats['fingerspelled'],
        'max_speedup': round(max(speedups, default=1.0), 2),
        'avg_lag': round(sum(lags) / len(lags), 3) if lags else 0,
        'unknown': [w for w, _ in unknown.most_common(30)],
    }
    return result, metrics


def glosses_to_text(glosses):
    """Глоссы одной реплики в строку для редактирования: #ДАКТИЛЬ, числа как есть."""
    return ' '.join(('#' + g['gloss']) if g['kind'] == 'fingerspell' else g['gloss'] for g in glosses)


def text_to_glosses(text, dictionary: Dictionary):
    """Обратная операция для ручной правки: «ЗДРАВСТВУЙТЕ СТУДЕНТ #SQL 2026»."""
    out = []
    for item in text.split():
        item = item.strip()
        if not item:
            continue
        if item.startswith('#') and len(item) > 1:
            letters = item[1:].upper()
            alphabet = 'lat' if re.fullmatch(r'[A-Z-]+', letters) else 'ru'
            out.append({'gloss': letters, 'kind': 'fingerspell', 'fingerspell': True, 'alphabet': alphabet,
                        'word': letters.lower(), 'src_start': None,
                        'duration': FINGERSPELL_EXTRA + LETTER * len(letters)})
        elif re.fullmatch(r'\d+(?:[.,]\d+)?', item):
            out.append({'gloss': item, 'kind': 'number', 'number': True, 'fingerspell': False,
                        'word': item, 'src_start': None, 'duration': NUMBER})
        else:
            gloss = item.upper()
            kind = 'marker' if gloss in (MARKER_PAST, MARKER_FUTURE, MARKER_NEG) else 'sign'
            hit = dictionary.lookup(gloss.lower().replace('-', ' '))
            out.append({'gloss': gloss, 'kind': kind, 'fingerspell': False, 'word': gloss.lower(),
                        'src_start': None, 'duration': hit[1] if hit else (MARKER if kind == 'marker' else DEFAULT_SIGN),
                        **({} if hit or kind == 'marker' else {'unknown': True})})
    return out
