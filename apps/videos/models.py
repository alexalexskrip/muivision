"""Видео, обработка, прогресс просмотра, закладки, плейлисты, подписки, модерация."""

import uuid
from pathlib import Path

from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.db import models
from django.urls import reverse

from apps.catalog.models import Category, Course, Lesson, Tag


def video_upload_path(instance, filename):
    ext = Path(filename).suffix.lower()
    return f'videos/original/{instance.uid}{ext}'


def signer_upload_path(instance, filename):
    ext = Path(filename).suffix.lower()
    return f'videos/signer/{instance.uid}{ext}'


def thumbnail_upload_path(instance, filename):
    return f'videos/thumbs/{instance.uid}.jpg'


class VideoQuerySet(models.QuerySet):
    def published(self):
        """Видео, которые видят пользователи: опубликовано, обработано, одобрено модератором."""
        return self.filter(
            is_published=True,
            status=Video.Status.READY,
            moderation_status=Video.Moderation.APPROVED,
        )

    def for_cards(self):
        """Всё, что нужно карточке, без N+1: автор, курс, категория, признак сурдоперевода."""
        from apps.ai.models import SignTrack

        ready_track = SignTrack.objects.filter(video=models.OuterRef('pk'), status=SignTrack.Status.READY)
        return (
            self.select_related('uploaded_by', 'lesson__course', 'category')
            .annotate(has_sign_track=models.Exists(ready_track))
        )

    def in_category(self, category):
        return self.filter(
            models.Q(category=category) | models.Q(lesson__course__categories=category)
        ).distinct()

    def search(self, query):
        """Полнотекстовый поиск: название, описание, курс, теги, транскрипт."""
        q = models.Q()
        for word in query.split():
            q &= (
                models.Q(title__icontains=word)
                | models.Q(description__icontains=word)
                | models.Q(lesson__title__icontains=word)
                | models.Q(lesson__course__title__icontains=word)
                | models.Q(tags__name__icontains=word)
                | models.Q(uploaded_by__last_name__icontains=word)
                | models.Q(subtitles__transcript__icontains=word)
            )
        return self.filter(q).distinct()


class Video(models.Model):
    """Видеоматериал (таблица videos).

    Колонки в БД — video_url и signer_video_url (db_column),
    в коде это файловые поля file и signer_file.
    """

    class VideoType(models.TextChoices):
        MAIN = 'main', 'Основное'
        SIGN_LANGUAGE = 'sign_language', 'С сурдопереводом'

    class Status(models.TextChoices):
        UPLOADED = 'uploaded', 'Загружено'
        PROCESSING = 'processing', 'В обработке'
        READY = 'ready', 'Готово'
        ERROR = 'error', 'Ошибка'

    class Moderation(models.TextChoices):
        PENDING = 'pending', 'На проверке'
        APPROVED = 'approved', 'Одобрено'
        NEEDS_FIX = 'needs_fix', 'Требует исправлений'
        REJECTED = 'rejected', 'Отклонено'

    class AIMode(models.TextChoices):
        AUTO = 'auto', 'Автоматический'
        SEMI = 'semi', 'С проверкой человеком'
        MANUAL = 'manual', 'Ручной (готовый перевод)'

    uid = models.UUIDField('публичный идентификатор', default=uuid.uuid4, unique=True, editable=False)
    title = models.CharField('название', max_length=255)
    description = models.TextField('описание', blank=True)

    lesson = models.ForeignKey(
        Lesson, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='videos', verbose_name='урок',
    )
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='videos', verbose_name='категория',
    )
    tags = models.ManyToManyField(Tag, blank=True, related_name='videos', verbose_name='теги')
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name='videos', verbose_name='загрузил',
    )

    file = models.FileField(
        'видеофайл', upload_to=video_upload_path, max_length=512, db_column='video_url',
        validators=[FileExtensionValidator(settings.VIDEO_ALLOWED_EXTENSIONS)],
    )
    signer_file = models.FileField(
        'видео сурдопереводчика', upload_to=signer_upload_path, max_length=512,
        db_column='signer_video_url', blank=True,
        help_text='Для ручного режима: готовое видео с переводчиком',
    )
    video_type = models.CharField('тип видео', max_length=16, choices=VideoType.choices, default=VideoType.MAIN)
    duration_seconds = models.PositiveIntegerField('длительность, с', null=True, blank=True)
    thumbnail = models.ImageField('превью', upload_to=thumbnail_upload_path, blank=True)
    hls_path = models.CharField('путь к HLS-плейлисту', max_length=512, blank=True)

    status = models.CharField('статус обработки', max_length=12, choices=Status.choices, default=Status.UPLOADED)
    processing_error = models.TextField('ошибка обработки', blank=True)
    ai_mode = models.CharField('режим ИИ', max_length=8, choices=AIMode.choices, default=AIMode.AUTO)
    speech_language = models.CharField(
        'язык речи', max_length=8, default='ru',
        choices=[('ru', 'Русский'), ('en', 'Английский'), ('auto', 'Определить автоматически')],
        help_text='Для распознавания речи и субтитров',
    )
    moderation_status = models.CharField(
        'модерация', max_length=10, choices=Moderation.choices, default=Moderation.PENDING,
    )
    is_published = models.BooleanField('опубликовано', default=False)
    views_count = models.PositiveIntegerField('просмотры', default=0)

    created_at = models.DateTimeField('загружено', auto_now_add=True)
    updated_at = models.DateTimeField('изменено', auto_now=True)
    published_at = models.DateTimeField('опубликовано в', null=True, blank=True)

    objects = VideoQuerySet.as_manager()

    class Meta:
        db_table = 'videos'
        ordering = ['-created_at']
        verbose_name = 'видео'
        verbose_name_plural = 'видео'
        indexes = [
            models.Index(fields=['is_published', '-published_at'], name='idx_videos_published'),
            models.Index(fields=['status'], name='idx_videos_status'),
            models.Index(fields=['-views_count'], name='idx_videos_views'),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('video_detail', kwargs={'uid': self.uid})

    @property
    def course(self) -> Course | None:
        return self.lesson.course if self.lesson_id else None

    @property
    def has_sign_translation(self) -> bool:
        if self.signer_file:
            return True
        if hasattr(self, 'has_sign_track'):  # аннотация из for_cards()
            return self.has_sign_track
        return self.sign_tracks.filter(status='ready').exists()

    @property
    def duration_display(self) -> str:
        if not self.duration_seconds:
            return ''
        h, rest = divmod(self.duration_seconds, 3600)
        m, s = divmod(rest, 60)
        return f'{h}:{m:02}:{s:02}' if h else f'{m}:{s:02}'


class UploadSession(models.Model):
    """Загрузка большого файла по частям с возможностью докачки."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='upload_sessions', verbose_name='пользователь')
    filename = models.CharField('имя файла', max_length=255)
    size = models.PositiveBigIntegerField('размер, байт')
    received = models.PositiveBigIntegerField('получено, байт', default=0)
    fingerprint = models.CharField('отпечаток файла', max_length=255, blank=True,
                                   help_text='имя + размер + дата изменения — для поиска незавершённой загрузки')
    created_at = models.DateTimeField('начата', auto_now_add=True)
    updated_at = models.DateTimeField('обновлена', auto_now=True)

    class Meta:
        db_table = 'upload_sessions'
        ordering = ['-created_at']
        verbose_name = 'сессия загрузки'
        verbose_name_plural = 'сессии загрузки'

    def __str__(self):
        return f'{self.filename}: {self.received}/{self.size}'

    @property
    def tmp_path(self) -> Path:
        return Path(settings.UPLOAD_TMP_DIR) / f'{self.id}.part'

    @property
    def extension(self) -> str:
        return Path(self.filename).suffix.lower().lstrip('.')

    @property
    def is_complete(self) -> bool:
        return self.received == self.size


class ProcessingJob(models.Model):
    """Задача фоновой обработки видео: журнал и метрики нагрузки."""

    class Kind(models.TextChoices):
        TRANSCODE = 'transcode', 'Транскодирование'
        ASR = 'asr', 'Распознавание речи'
        GLOSS = 'gloss', 'Глоссирование'
        SIGN = 'sign', 'Синтез сурдоперевода'

    class Status(models.TextChoices):
        QUEUED = 'queued', 'В очереди'
        RUNNING = 'running', 'Выполняется'
        DONE = 'done', 'Готово'
        FAILED = 'failed', 'Ошибка'

    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='jobs', verbose_name='видео')
    kind = models.CharField('тип', max_length=10, choices=Kind.choices)
    status = models.CharField('статус', max_length=8, choices=Status.choices, default=Status.QUEUED)
    started_at = models.DateTimeField('начало', null=True, blank=True)
    finished_at = models.DateTimeField('окончание', null=True, blank=True)
    error = models.TextField('ошибка', blank=True)
    metrics = models.JSONField('метрики', default=dict, blank=True)
    created_at = models.DateTimeField('создано', auto_now_add=True)

    class Meta:
        db_table = 'processing_jobs'
        ordering = ['-created_at']
        verbose_name = 'задача обработки'
        verbose_name_plural = 'задачи обработки'

    def __str__(self):
        return f'{self.get_kind_display()}: {self.video} ({self.get_status_display()})'


class Progress(models.Model):
    """Прогресс просмотра (таблица progress).

    Хранит позицию просмотра (current_position_seconds) и связан с конкретным видео —
    у урока может быть несколько видео.
    """

    class Status(models.TextChoices):
        IN_PROGRESS = 'in_progress', 'В процессе'
        WATCHED = 'watched', 'Просмотрено'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='progress', verbose_name='пользователь')
    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='progress', verbose_name='видео')
    status = models.CharField('статус', max_length=12, choices=Status.choices, default=Status.IN_PROGRESS)
    current_position_seconds = models.PositiveIntegerField('позиция, с', default=0)
    last_watched_at = models.DateTimeField('последний просмотр', auto_now=True)

    class Meta:
        db_table = 'progress'
        ordering = ['-last_watched_at']
        verbose_name = 'прогресс просмотра'
        verbose_name_plural = 'прогресс просмотра'
        constraints = [models.UniqueConstraint(fields=['user', 'video'], name='uq_progress_user_video')]

    def __str__(self):
        return f'{self.user} — {self.video}: {self.current_position_seconds} с'


class Bookmark(models.Model):
    """Закладка по таймкоду."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='bookmarks', verbose_name='пользователь')
    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='bookmarks', verbose_name='видео')
    position_seconds = models.PositiveIntegerField('таймкод, с')
    note = models.CharField('заметка', max_length=255, blank=True)
    created_at = models.DateTimeField('создана', auto_now_add=True)

    class Meta:
        db_table = 'bookmarks'
        ordering = ['video', 'position_seconds']
        verbose_name = 'закладка'
        verbose_name_plural = 'закладки'

    def __str__(self):
        return f'{self.video} @ {self.position_seconds} с'


class Playlist(models.Model):
    """Плейлист пользователя (пункт «Плейлисты» в меню макета)."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name='playlists', verbose_name='владелец')
    title = models.CharField('название', max_length=255)
    is_public = models.BooleanField('открытый', default=False)
    videos = models.ManyToManyField(Video, through='PlaylistItem', related_name='playlists', verbose_name='видео')
    created_at = models.DateTimeField('создан', auto_now_add=True)

    class Meta:
        db_table = 'playlists'
        ordering = ['-created_at']
        verbose_name = 'плейлист'
        verbose_name_plural = 'плейлисты'

    def __str__(self):
        return self.title


class PlaylistItem(models.Model):
    playlist = models.ForeignKey(Playlist, on_delete=models.CASCADE, related_name='items')
    video = models.ForeignKey(Video, on_delete=models.CASCADE)
    position = models.PositiveIntegerField('позиция', default=0)

    class Meta:
        db_table = 'playlist_items'
        ordering = ['playlist', 'position']
        constraints = [models.UniqueConstraint(fields=['playlist', 'video'], name='uq_playlist_video')]
        verbose_name = 'элемент плейлиста'
        verbose_name_plural = 'элементы плейлиста'


class Subscription(models.Model):
    """Подписка на курс (пункт «Мои подписки» в меню макета)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='subscriptions', verbose_name='пользователь')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='subscribers', verbose_name='курс')
    created_at = models.DateTimeField('оформлена', auto_now_add=True)

    class Meta:
        db_table = 'subscriptions'
        constraints = [models.UniqueConstraint(fields=['user', 'course'], name='uq_subscription')]
        verbose_name = 'подписка'
        verbose_name_plural = 'подписки'

    def __str__(self):
        return f'{self.user} → {self.course}'


class ModerationReview(models.Model):
    """Решение модератора по видео или сурдопереводу."""

    class Decision(models.TextChoices):
        APPROVED = 'approved', 'Одобрено'
        REJECTED = 'rejected', 'Отклонено'
        NEEDS_FIX = 'needs_fix', 'Требует исправлений'

    video = models.ForeignKey(Video, on_delete=models.CASCADE, related_name='reviews', verbose_name='видео')
    moderator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                  related_name='reviews', verbose_name='модератор')
    decision = models.CharField('решение', max_length=10, choices=Decision.choices)
    comment = models.TextField('комментарий', blank=True)
    sign_approved = models.BooleanField('сурдоперевод утверждён', default=False,
                                        help_text='Вместе с видео утверждена дорожка сурдоперевода')
    created_at = models.DateTimeField('дата', auto_now_add=True)

    class Meta:
        db_table = 'moderation_reviews'
        ordering = ['-created_at']
        verbose_name = 'решение модератора'
        verbose_name_plural = 'модерация'

    def __str__(self):
        return f'{self.video}: {self.get_decision_display()}'
