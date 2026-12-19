"""ИИ-модуль: субтитры и транскрипт (ASR), дорожки сурдоперевода (глоссы), словарь жестов РЖЯ."""

from django.db import models

from apps.videos.models import Video


def subtitle_upload_path(instance, filename):
    return f'subtitles/{instance.video.uid}.{instance.language}.vtt'


class Subtitle(models.Model):
    """Субтитры WebVTT и полный транскрипт видео."""

    class Source(models.TextChoices):
        ASR = 'asr', 'Распознано ИИ'
        EDITED = 'edited', 'Распознано ИИ, исправлено'
        MANUAL = 'manual', 'Загружено вручную'

    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='subtitles', verbose_name='видео')
    language = models.CharField('язык', max_length=8, default='ru')
    source = models.CharField('источник', max_length=8, choices=Source.choices, default=Source.ASR)
    vtt_file = models.FileField('файл WebVTT', upload_to=subtitle_upload_path, blank=True)
    transcript = models.TextField('транскрипт', blank=True, help_text='Полный текст для поиска')
    segments = models.JSONField(
        'сегменты', default=list, blank=True,
        help_text='[{"start": 0.0, "end": 2.5, "text": "...", "speaker": "S1", "words": [...]}]',
    )
    model_version = models.CharField('версия модели', max_length=64, blank=True)
    confidence = models.FloatField('средняя уверенность', null=True, blank=True)
    created_at = models.DateTimeField('создано', auto_now_add=True)
    updated_at = models.DateTimeField('изменено', auto_now=True)

    class Meta:
        db_table = 'subtitles'
        verbose_name = 'субтитры'
        verbose_name_plural = 'субтитры'
        constraints = [models.UniqueConstraint(fields=['video', 'language'], name='uq_subtitle_lang')]

    def __str__(self):
        return f'{self.video} [{self.language}]'

    @property
    def is_human_checked(self):
        """Исправленные или загруженные человеком субтитры повторное распознавание не перезаписывает."""
        return self.source in (self.Source.EDITED, self.Source.MANUAL)

    def set_segments(self, segments):
        self.segments = segments
        self.transcript = ' '.join(' '.join(str(s.get('text', '')).split()) for s in segments)


class SignTrack(models.Model):
    """Дорожка сурдоперевода: последовательность глоссов РЖЯ с таймкодами."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает'
        PROCESSING = 'processing', 'Обрабатывается'
        REVIEW = 'review', 'На проверке'
        READY = 'ready', 'Готово'
        ERROR = 'error', 'Ошибка'

    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='sign_tracks', verbose_name='видео')
    title = models.CharField('название дорожки', max_length=100, default='РЖЯ — аватар')
    language = models.CharField('жестовый язык', max_length=8, default='rsl', help_text='rsl — русский жестовый язык')
    status = models.CharField('статус', max_length=10, choices=Status.choices, default=Status.PENDING)
    glosses = models.JSONField(
        'глоссы', default=list, blank=True,
        help_text='[{"start": 1.2, "end": 1.8, "gloss": "ЛЕКЦИЯ", "word": "лекция", "fingerspell": false}]',
    )
    is_default = models.BooleanField('по умолчанию', default=True)
    edited_manually = models.BooleanField('исправлено вручную', default=False)
    model_version = models.CharField('версия модели', max_length=64, blank=True)
    created_at = models.DateTimeField('создано', auto_now_add=True)
    updated_at = models.DateTimeField('изменено', auto_now=True)

    class Meta:
        db_table = 'sign_tracks'
        ordering = ['video', '-is_default']
        verbose_name = 'дорожка сурдоперевода'
        verbose_name_plural = 'дорожки сурдоперевода'

    def __str__(self):
        return f'{self.video}: {self.title}'


class Gesture(models.Model):
    """Жест словаря РЖЯ: слово (лемма) → анимация 2D-аватара."""

    gloss = models.CharField('глосс', max_length=100, unique=True, help_text='Например: УНИВЕРСИТЕТ')
    lemma = models.CharField('лемма', max_length=100, db_index=True, help_text='Начальная форма слова')
    synonyms = models.CharField('синонимы', max_length=255, blank=True, help_text='Через запятую')
    topic = models.CharField('тема', max_length=40, blank=True, db_index=True)
    animation = models.JSONField(
        'анимация', default=dict, blank=True,
        help_text='Ключевые кадры позы рук/корпуса для 2D-аватара',
    )
    duration_ms = models.PositiveIntegerField('длительность, мс', default=700)
    description = models.TextField('описание жеста', blank=True)
    verified = models.BooleanField('проверено сурдопереводчиком', default=False)

    class Meta:
        db_table = 'gestures'
        ordering = ['gloss']
        verbose_name = 'жест'
        verbose_name_plural = 'словарь жестов'

    def __str__(self):
        return self.gloss
