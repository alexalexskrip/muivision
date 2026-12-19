"""Демонстрационные просмотры для панелей аналитики.

Все созданные записи помечены is_synthetic=True, а страницы аналитики показывают плашку
«Демонстрационные данные». Повторный запуск заменяет прежние демо-просмотры; --clear только удаляет.
"""

import math
import random
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.models import VideoView
from apps.videos.models import Video


class Command(BaseCommand):
    help = 'Создаёт демонстрационные просмотры (помечены как синтетические) для графиков аналитики'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=90)
        parser.add_argument('--per-day', type=int, default=30, help='Средний объём просмотров в день по всем видео')
        parser.add_argument('--clear', action='store_true', help='Только удалить демо-просмотры')

    @transaction.atomic
    def handle(self, *args, days, per_day, clear, **opts):
        deleted, _ = VideoView.objects.filter(is_synthetic=True).delete()
        if clear:
            self.stdout.write(f'Удалено демо-просмотров: {deleted}')
            return
        rnd = random.Random(2026)
        videos = list(Video.objects.published().filter(duration_seconds__gt=0))
        if not videos:
            self.stdout.write('Нет опубликованных видео — сначала seed_videos.')
            return
        students = list(User.objects.filter(role=User.Role.STUDENT))
        # популярность: несколько «хитов» и длинный хвост
        weights = {v.pk: 1 / (i + 1) ** 0.8 for i, v in enumerate(sorted(videos, key=lambda v: -v.views_count))}
        total_w = sum(weights.values())
        has_sign = {v.pk: v.has_sign_translation for v in videos}
        today = timezone.localdate()
        rows = []
        for back in range(days - 1, -1, -1):
            day = today - timedelta(days=back)
            # рост к концу периода + провал на выходных + шум
            trend = 0.6 + 0.4 * (days - back) / days
            weekend = 0.45 if day.weekday() >= 5 else 1.0
            n = max(0, int(rnd.gauss(per_day * trend * weekend, per_day * 0.15)))
            for _ in range(n):
                v = self._pick(rnd, videos, weights, total_w)
                rows.append(self._view(rnd, v, day, students, has_sign[v.pk]))
        VideoView.objects.bulk_create(rows, batch_size=1000)
        self.stdout.write(self.style.SUCCESS(
            f'Создано демо-просмотров: {len(rows)} за {days} дн. по {len(videos)} видео (помечены как синтетические).'))

    @staticmethod
    def _pick(rnd, videos, weights, total):
        x = rnd.random() * total
        for v in videos:
            x -= weights[v.pk]
            if x <= 0:
                return v
        return videos[-1]

    @staticmethod
    def _view(rnd, video, day, students, has_sign):
        d = video.duration_seconds
        # удержание: часть уходит в первые секунды, дальше плавный спад; ~35 % досматривают
        r = rnd.random()
        if r < 0.12:
            frac = rnd.uniform(0, 0.05)
        elif r < 0.35:
            frac = 1.0
        else:
            frac = min(1.0, -math.log(1 - rnd.random() * 0.95) / 2.2)
        far = int(d * frac)
        user = rnd.choice(students) if students and rnd.random() < 0.75 else None
        sign = has_sign and rnd.random() < 0.18
        return VideoView(
            video=video, user=user, date=day, max_position=far,
            watched_seconds=int(far * rnd.uniform(0.85, 1.1)),
            sign_on=sign, captions_on=sign or rnd.random() < 0.3, is_synthetic=True,
        )
