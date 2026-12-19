"""Клиент языковой модели через OpenAI-совместимый API (/chat/completions).

Без внешних зависимостей — только urllib. Ключ, адрес и модель берутся из настроек
(LLM_API_KEY, LLM_BASE_URL, LLM_MODEL), которые читаются из .env или окружения.
"""

import json
import re
import time
import urllib.error
import urllib.request

from django.conf import settings


class LLMError(Exception):
    pass


def configured():
    return bool(settings.LLM_API_KEY and settings.LLM_BASE_URL and settings.LLM_MODEL)


def chat(messages, *, temperature=0.2, max_tokens=4000, timeout=None, retries=1):
    """Запрос к модели; возвращает (текст ответа, сведения: время, токены)."""
    if not configured():
        raise LLMError('языковая модель не настроена (LLM_API_KEY, LLM_BASE_URL, LLM_MODEL)')
    body = json.dumps({'model': settings.LLM_MODEL, 'messages': messages,
                       'temperature': temperature, 'max_tokens': max_tokens}).encode('utf-8')
    req = urllib.request.Request(
        settings.LLM_BASE_URL + '/chat/completions', data=body, method='POST',
        headers={'Authorization': f'Bearer {settings.LLM_API_KEY}', 'Content-Type': 'application/json',
                 'User-Agent': 'muivision/1.0'})
    last = None
    for attempt in range(retries + 1):
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout or settings.LLM_TIMEOUT) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            text = data['choices'][0]['message']['content'] or ''
            usage = data.get('usage') or {}
            return text, {'seconds': round(time.monotonic() - started, 2),
                          'prompt_tokens': usage.get('prompt_tokens', 0),
                          'completion_tokens': usage.get('completion_tokens', 0)}
        except urllib.error.HTTPError as e:
            detail = e.read().decode('utf-8', 'replace')[:200]
            last = LLMError(f'HTTP {e.code}: {detail}')
            if e.code in (400, 401, 403, 404):   # повтор не поможет
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = LLMError(f'нет связи с сервисом: {e}')
        except (KeyError, IndexError, ValueError) as e:
            last = LLMError(f'непонятный ответ сервиса: {e}')
        if attempt < retries:
            time.sleep(2 * (attempt + 1))
    raise last


def extract_json(text):
    """JSON из ответа модели: допускаем обёртку ```json … ``` и пояснения вокруг."""
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find('{'), text.rfind('}')
        if start < 0 or end <= start:
            raise LLMError('в ответе модели нет JSON')
        try:
            return json.loads(text[start:end + 1])
        except ValueError as e:
            raise LLMError(f'неверный JSON в ответе модели: {e}')
