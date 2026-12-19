"""Загрузка базового словаря жестов из apps/ai/data/gestures_ru.txt.

Повторный запуск безопасен: новые жесты добавляются, у существующих обновляются лемма, синонимы,
тема и длительность. Анимация, описание и отметка «проверено» не трогаются — их ведут вручную.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.ai.models import Gesture

DATA = Path(__file__).resolve().parents[2] / 'data' / 'gestures_ru.txt'


def parse_dictionary(path=DATA):
    rows = []
    for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = [p.strip() for p in line.split('|')]
        if len(parts) < 4:
            raise CommandError(f'{path.name}:{n}: ожидается «ГЛОСС | лемма | синонимы | тема [| мс]»')
        gloss, lemma, synonyms, topic = parts[:4]
        duration = int(parts[4]) if len(parts) > 4 and parts[4] else 700
        rows.append({'gloss': gloss.upper(), 'lemma': lemma.lower(), 'synonyms': synonyms.lower(),
                     'topic': topic, 'duration_ms': duration})
    return rows


class Command(BaseCommand):
    help = 'Загрузить или обновить базовый словарь жестов РЖЯ'

    def handle(self, *args, **options):
        created = updated = 0
        for row in parse_dictionary():
            gloss = row.pop('gloss')
            _, was_created = Gesture.objects.update_or_create(gloss=gloss, defaults=row)
            created += was_created
            updated += not was_created
        self.stdout.write(self.style.SUCCESS(
            f'Словарь жестов: добавлено {created}, обновлено {updated}, всего {Gesture.objects.count()}.'))
