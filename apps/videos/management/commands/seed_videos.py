"""Демо-видео для разработки: `py manage.py seed_videos [--count 16] [--reset]`.

Требует FFmpeg и выполненную команду seed_demo. Видео — неподвижный кадр с тишиной,
нужны только для наполнения страниц.
"""

import random
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.models import User
from apps.ai import gloss
from apps.ai.models import SignTrack, Subtitle
from apps.catalog.models import Category, Lesson, Tag
from apps.videos.demo_media import make_thumbnail, make_video
from apps.videos.models import Video

EXTRA_VIDEOS = [
    # Видео вне курсов: мероприятия, объявления
    ('День открытых дверей МУИВ', 'Запись мероприятия для абитуриентов', 'history'),
    ('Инклюзивное образование в университете', 'Как устроена поддержка студентов с нарушением слуха', None),
    ('Научная конференция: искусственный интеллект', 'Пленарное заседание', 'it'),
    ('Как пользоваться электронной библиотекой', 'Инструкция для студентов', None),
]

TAGS = ['лекция', 'семинар', 'основы', 'экзамен', 'практика', 'инклюзия']

DEMO_LINES = [
    'Здравствуйте, уважаемые студенты.',
    'Сегодня на лекции мы рассмотрим тему: «{topic}».',
    '{desc}',
    'Сначала вспомним основные понятия прошлого занятия.',
    'Затем разберём примеры и ответим на вопросы.',
    'Если что-то непонятно, отметьте этот момент закладкой.',
    'Субтитры и сурдоперевод формируются автоматически.',
    'Перейдём к первому вопросу нашей темы.',
]


def demo_segments(title, desc):
    """Демонстрационные субтитры на первые ~40 секунд (настоящие появятся после распознавания речи)."""
    topic = title.split('. ')[-1]
    segments, t = [], 1.0
    for line in DEMO_LINES:
        text = line.format(topic=topic, desc=desc)
        length = max(2.5, len(text) / 14)
        segments.append({'start': round(t, 2), 'end': round(t + length, 2), 'text': text})
        t += length + 0.4
    return segments


class Command(BaseCommand):
    help = 'Создать демонстрационные видео с превью (FFmpeg + Pillow)'

    def add_arguments(self, parser):
        parser.add_argument('--count', type=int, default=16, help='Сколько видео создать (макс. по урокам + 4)')
        parser.add_argument('--reset', action='store_true', help='Удалить ранее созданные демо-видео')
        parser.add_argument('--seed', type=int, default=42)

    def handle(self, *args, count, reset, seed, **options):
        rng = random.Random(seed)
        if not Lesson.objects.exists():
            raise CommandError('Сначала выполните: py manage.py seed_demo')

        if reset:
            deleted = Video.objects.filter(description__startswith='[демо]')
            for v in deleted:
                for f in (v.file, v.thumbnail):
                    if f:
                        f.delete(save=False)
            n = deleted.count()
            deleted.delete()
            self.stdout.write(f'Удалено демо-видео: {n}')

        tags = [Tag.objects.get_or_create(name=t)[0] for t in TAGS]
        categories = {c.slug: c for c in Category.objects.all()}
        admin = User.objects.filter(role=User.Role.ADMIN).first()

        items = []
        for lesson in Lesson.objects.select_related('course__teacher').order_by('course_id', 'order_num'):
            items.append((f'{lesson.course.title}. {lesson.title}', lesson.course.teacher, lesson, None,
                          f'Лекция {lesson.order_num} курса «{lesson.course.title}».'))
        for title, desc, cat in EXTRA_VIDEOS:
            items.append((title, admin, None, categories.get(cat), desc))
        rng.shuffle(items)

        media = Path(settings.MEDIA_ROOT)
        now = timezone.now()
        created = 0
        dictionary = gloss.Dictionary.from_db()
        for index, (title, author, lesson, category, desc) in enumerate(items[:count]):
            if Video.objects.filter(title=title).exists():
                continue
            video = Video(
                title=title, uploaded_by=author, lesson=lesson, category=category,
                description=f'[демо] {desc}',
                status=Video.Status.READY, moderation_status=Video.Moderation.APPROVED,
                is_published=True, ai_mode=Video.AIMode.AUTO,
                views_count=int(rng.lognormvariate(6.5, 1.3)),
                published_at=now - timedelta(days=rng.randint(0, 60), hours=rng.randint(0, 23)),
            )
            seconds = rng.randint(4, 40) * 60 + rng.randint(0, 59)
            video.duration_seconds = seconds

            lecturer = f'{author.last_name} {author.first_name[:1]}.' if author else 'МУИВ'
            thumb_rel = f'videos/thumbs/{video.uid}.jpg'
            video_rel = f'videos/original/{video.uid}.mp4'
            self.stdout.write(f'[{index + 1}] {title} ({seconds // 60} мин)…')
            make_thumbnail(media / thumb_rel, title.split('. ')[-1], f'Лектор: {lecturer}', index)
            make_video(media / thumb_rel, media / video_rel, seconds)
            video.thumbnail.name = thumb_rel
            video.file.name = video_rel
            video.save()
            video.tags.set(rng.sample(tags, 2))

            segments = demo_segments(title, desc)
            Subtitle.objects.create(video=video, transcript=' '.join(s['text'] for s in segments),
                                    segments=segments, model_version='demo')
            if rng.random() < 0.6:
                glosses, _ = gloss.translate_segments(segments, dictionary)
                SignTrack.objects.create(video=video, status=SignTrack.Status.READY,
                                         model_version='rules-v1/demo', glosses=glosses)
            created += 1

        self.stdout.write(self.style.SUCCESS(f'Создано видео: {created}. Всего опубликовано: '
                                             f'{Video.objects.published().count()}.'))
