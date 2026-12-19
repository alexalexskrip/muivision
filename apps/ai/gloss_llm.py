"""Перевод субтитров в глоссы РЖЯ языковой моделью.

Модель лучше правил справляется с порядком слов РЖЯ (тема — комментарий, время в начале,
вопросительное слово в конце), с перефразированием и опусканием лишнего. Но её ответ
не принимается на веру:

* модель получает список жестов словаря и обязана пользоваться только им;
* каждый глосс ответа проверяется: жест словаря, маркер, число или дактиль (#СЛОВО);
  слово не из словаря, которое модель «придумала», передаётся дактилем;
* реплики, которые модель не вернула или вернула пустыми, и все реплики при ошибке
  связи переводятся правилами (apps/ai/gloss.py) — сурдоперевод строится всегда;
* тайминг считает не модель, а та же функция, что и для правил: жест привязывается
  к произнесённому слову по пословным таймкодам Whisper.

Текст субтитров при этом отправляется во внешний сервис (LLM_BASE_URL).
"""

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings

from . import gloss, llm

ENGINE_VERSION = 'llm-v1'

SYSTEM_PROMPT = """Ты — переводчик с русского языка на русский жестовый язык (РЖЯ) для сурдоперевода \
учебных лекций. Переводи каждую реплику субтитров в последовательность глоссов.

Правила записи:
- Глосс — жест, записанный ЗАГЛАВНЫМИ буквами. Используй ТОЛЬКО глоссы из списка словаря ниже.
- Слово, которого нет в словаре (термин, имя, название, латиница), передавай дактилем: #СЛОВО \
(в начальной форме; имена и латиница — как написаны, например #PYTHON, #ИВАНОВ).
- Числа пиши цифрами: 2026, 15.
- Маркеры: БЫЛО — после действия в прошедшем времени, БУДЕТ — перед действием в будущем, \
НЕ — перед отрицаемым словом.

Грамматика РЖЯ (упрощённо):
- нет падежей, предлогов (кроме имеющих жест), связки «быть» в настоящем времени;
- время и место — в начале: ЗАВТРА ЛЕКЦИЯ БУДЕТ…;
- тема, затем комментарий: ДАННЫЕ ТАБЛИЦА ХРАНИТЬ;
- в вопросе вопросительное слово — в конце: ДАННЫЕ ХРАНИТЬ ГДЕ;
- опускай слова-паразиты, повторы и то, что не несёт смысла;
- реплика может стать короче исходной, но смысл сохраняется; не добавляй ничего от себя.

Ответ — только JSON без пояснений:
{"segments": [{"n": <номер реплики>, "glosses": "<глоссы через пробел>"}]}
Верни все реплики запроса с теми же номерами."""

TOKEN_RE = re.compile(r'#?[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*|\d+(?:[.,]\d+)?')


def vocabulary(dictionary: gloss.Dictionary):
    glosses = {g for g, _ in dictionary.entries.values()} | {g for g, _ in dictionary.phrases.values()}
    return sorted(glosses | {gloss.MARKER_PAST, gloss.MARKER_FUTURE, gloss.MARKER_NEG})


def build_messages(batch, vocab):
    system = SYSTEM_PROMPT + '\n\nСловарь жестов:\n' + ' '.join(vocab)
    payload = [{'n': n, 'text': seg.get('text', '').strip()} for n, seg in batch]
    return [{'role': 'system', 'content': system},
            {'role': 'user', 'content': json.dumps({'segments': payload}, ensure_ascii=False)}]


def request_batch(batch, vocab):
    """Один запрос к модели → {номер реплики: строка глоссов}, сведения о запросе."""
    text, info = llm.chat(build_messages(batch, vocab))
    data = llm.extract_json(text)
    items = data.get('segments') if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise llm.LLMError('в ответе нет списка segments')
    wanted = {n for n, _ in batch}
    out = {}
    for item in items:
        if isinstance(item, dict) and item.get('n') in wanted and isinstance(item.get('glosses'), str):
            out[item['n']] = item['glosses']
    return out, info


def validate(text, dictionary: gloss.Dictionary, vocab_set, stats: Counter, unknown: Counter):
    """Строка глоссов модели → чистая строка: только словарь, маркеры, числа, дактиль."""
    out = []
    for item in TOKEN_RE.findall(text.replace('ё', 'е').replace('Ё', 'Е')):
        if item[0].isdigit():
            out.append(item)
            continue
        if item.startswith('#'):
            stats['content'] += 1
            stats['fingerspelled'] += 1
            out.append(item.upper())
            continue
        g = item.upper()
        if g in (gloss.MARKER_PAST, gloss.MARKER_FUTURE, gloss.MARKER_NEG):
            out.append(g)
            continue
        stats['content'] += 1
        hit = g if g in vocab_set else None
        if not hit:  # модель написала слово, а не глосс: ищем жест по словарю
            word = item.lower()
            found = dictionary.lookup(word, gloss.analyze(gloss.Token(item, 0, 0)).lemma)
            hit = found[0] if found else None
        if hit:
            stats['known'] += 1
            out.append(hit)
        else:
            stats['fingerspelled'] += 1
            unknown[item.lower()] += 1
            out.append('#' + g)
    return ' '.join(out)


def attach_timing(glosses, seg, dictionary: gloss.Dictionary):
    """Привязывает жесты к произнесённым словам: жест начинается вместе со своим словом."""
    tokens = [gloss.analyze(t) for t in gloss.tokenize(seg)]
    used = set()
    for g in glosses:
        for i, t in enumerate(tokens):
            if i in used:
                continue
            hit = dictionary.lookup(t.lower, t.lemma)
            if (hit and hit[0] == g['gloss']) or g['gloss'] in (t.text.upper(), (t.lemma or '').upper()):
                g['src_start'], g['word'] = t.start, t.text
                used.add(i)
                break
    if '?' in seg.get('text', ''):
        for g in glosses:
            g['q'] = True
    return glosses


def translate_segments(segments, dictionary: gloss.Dictionary):
    """Как gloss.translate_segments, но переводит модель; при сбое — правила."""
    stats, unknown = Counter(), Counter()
    vocab = vocabulary(dictionary)
    vocab_set = set(vocab)
    indexed = list(enumerate(segments))
    size = max(1, settings.LLM_BATCH)
    batches = [indexed[i:i + size] for i in range(0, len(indexed), size)]

    answers, infos, errors = {}, [], []

    def run(batch):
        try:
            return request_batch(batch, vocab), None
        except llm.LLMError as e:
            return None, str(e)

    with ThreadPoolExecutor(max_workers=max(1, settings.LLM_WORKERS)) as pool:
        for result, error in pool.map(run, batches):
            if error:
                errors.append(error)
            else:
                answers.update(result[0])
                infos.append(result[1])

    per_segment, by_model = [], 0
    for n, seg in indexed:
        text = answers.get(n, '').strip()
        clean = validate(text, dictionary, vocab_set, stats, unknown) if text else ''
        if clean:
            by_model += 1
            stats['words'] += len(gloss.WORD_RE.findall(seg.get('text', '')))
            per_segment.append(attach_timing(gloss.text_to_glosses(clean, dictionary), seg, dictionary))
        else:
            per_segment.append(gloss.translate_segment(seg, dictionary, stats, unknown))
    for glosses in per_segment:
        for g in glosses:
            g.pop('unknown', None)

    result, metrics = gloss.finalize(segments, per_segment, stats, unknown)
    metrics.update({
        'engine': 'llm' if by_model else 'rules',
        'llm_model': settings.LLM_MODEL,
        'llm_segments': by_model,
        'rules_segments': len(segments) - by_model,
        'llm_requests': len(batches),
        'llm_seconds': round(sum(i['seconds'] for i in infos), 1),
        'llm_tokens': sum(i['prompt_tokens'] + i['completion_tokens'] for i in infos),
    })
    if errors:
        metrics['llm_errors'] = errors[:3]
    return result, metrics


def translate(segments, dictionary: gloss.Dictionary):
    """Выбор движка по настройке GLOSS_ENGINE → (глоссы, метрики, версия модели)."""
    if settings.GLOSS_ENGINE == 'llm' and llm.configured():
        glosses, metrics = translate_segments(segments, dictionary)
        if metrics['engine'] == 'llm':
            return glosses, metrics, f'{ENGINE_VERSION}:{settings.LLM_MODEL}'
        return glosses, metrics, 'rules-v1'
    glosses, metrics = gloss.translate_segments(segments, dictionary)
    metrics['engine'] = 'rules'
    return glosses, metrics, 'rules-v1'
