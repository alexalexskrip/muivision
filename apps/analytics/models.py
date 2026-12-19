"""Сбор данных для аналитики: каждый просмотр — отдельная запись."""

from django.conf import settings
from django.db import models


class VideoView(models.Model):
    """Просмотр видео (таблица video_views).

    Создаётся при открытии страницы видео; плеер присылает фактически просмотренное время,
    дальнюю точку просмотра и включённые средства доступности. Отсюда считаются просмотры по дням,
    уникальные зрители, время просмотра, досмотр, кривая удержания и доля просмотров с сурдопереводом.
    """

    video = models.ForeignKey('videos.Video', on_delete=models.CASCADE, related_name='views', verbose_name='видео')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='video_views', verbose_name='зритель')
    date = models.DateField('дата', db_index=True)
    started_at = models.DateTimeField('начало', auto_now_add=True)
    watched_seconds = models.PositiveIntegerField('просмотрено, с', default=0)
    max_position = models.PositiveIntegerField('дальняя точка, с', default=0)
    sign_on = models.BooleanField('сурдоперевод включён', default=False)
    captions_on = models.BooleanField('субтитры включены', default=False)
    is_synthetic = models.BooleanField('демонстрационные данные', default=False,
                                       help_text='Создано командой seed_analytics для демонстрации графиков')

    class Meta:
        db_table = 'video_views'
        ordering = ['-started_at']
        verbose_name = 'просмотр'
        verbose_name_plural = 'просмотры'
        indexes = [models.Index(fields=['video', 'date'], name='idx_views_video_date')]

    def __str__(self):
        return f'{self.video} {self.date}: {self.watched_seconds} с'
