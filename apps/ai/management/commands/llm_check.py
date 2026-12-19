"""Проверка подключения к языковой модели и сравнение перевода в глоссы с правилами."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ai import gloss, gloss_llm, llm

SAMPLES = [
    'Здравствуйте, студенты! Сегодня мы поговорим о базах данных.',
    'Где хранятся данные в реляционной базе?',
    'В прошлый раз мы не успели разобрать нормализацию.',
    'Завтра будет контрольная работа по SQL.',
]


class Command(BaseCommand):
    help = 'Проверяет языковую модель (LLM_*) и показывает перевод в глоссы рядом с правилами'

    def add_arguments(self, parser):
        parser.add_argument('--text', action='append', help='Своя фраза (можно несколько)')

    def handle(self, *args, text=None, **opts):
        if not llm.configured():
            raise CommandError('Не настроено: задайте LLM_API_KEY, LLM_BASE_URL и LLM_MODEL в .env')
        host = settings.LLM_BASE_URL.split('/')[2] if '//' in settings.LLM_BASE_URL else settings.LLM_BASE_URL
        self.stdout.write(f'Сервис: {host}, модель: {settings.LLM_MODEL}, движок глоссов: {settings.GLOSS_ENGINE}')
        segments = [{'start': i * 5.0, 'end': i * 5.0 + 4.5, 'text': t} for i, t in enumerate(text or SAMPLES)]
        dictionary = gloss.Dictionary.from_db()
        rules, _ = gloss.translate_segments([dict(s) for s in segments], dictionary)
        model, metrics = gloss_llm.translate_segments([dict(s) for s in segments], dictionary)
        if metrics['engine'] != 'llm':
            raise CommandError('Модель не ответила: ' + '; '.join(metrics.get('llm_errors', ['нет ответа'])))
        for n, seg in enumerate(segments):
            self.stdout.write(f'\n{seg["text"]}')
            self.stdout.write(f'  правила: {gloss.glosses_to_text([g for g in rules if g["segment"] == n])}')
            self.stdout.write(f'  модель:  {gloss.glosses_to_text([g for g in model if g["segment"] == n])}')
        self.stdout.write(self.style.SUCCESS(
            f'\nМодель отвечает: {metrics["llm_seconds"]} с, {metrics["llm_tokens"]} токенов, '
            f'покрытие словарём {round(metrics["coverage"] * 100)} %.'))
