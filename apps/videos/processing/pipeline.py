"""Очередь обработки видео на таблице processing_jobs.

Без внешнего брокера: задача — строка в БД, «захват» задачи — атомарный UPDATE
по статусу, поэтому несколько воркеров не возьмут одну задачу дважды.

Цепочка: транскодирование → распознавание речи (→ глоссы → сурдоперевод, этапы 8–9).
Ошибка транскодирования делает видео недоступным («ошибка»); ошибка следующих шагов —
нет: видео смотрится, а в студии видна упавшая задача с кнопкой повтора.
"""

import logging
import threading
import time
import traceback
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone

from ..models import ProcessingJob, Video
from .ffmpeg import MediaError, make_thumbnail, probe, transcode_hls

log = logging.getLogger(__name__)

PROGRESS_SAVE_INTERVAL = 1.5  # с — не чаще обновляем процент в БД
NEXT_STEP = {ProcessingJob.Kind.TRANSCODE: ProcessingJob.Kind.ASR,
             ProcessingJob.Kind.ASR: ProcessingJob.Kind.GLOSS}


def enqueue(video: Video, kind=ProcessingJob.Kind.TRANSCODE, **params) -> ProcessingJob:
    """Ставит задачу в очередь. В режиме thread/sync запускает её сразу после коммита.

    params — параметры задачи (например, force=True), хранятся в metrics.
    """
    if kind == ProcessingJob.Kind.TRANSCODE:
        video.status = Video.Status.UPLOADED
        video.processing_error = ''
        video.save(update_fields=['status', 'processing_error', 'updated_at'])
    job = ProcessingJob.objects.create(video=video, kind=kind, metrics={'percent': 0, **params})

    mode = settings.VIDEO_PROCESSING_MODE
    if mode == 'sync':
        transaction.on_commit(lambda: run_job(job.pk))
    elif mode == 'thread':
        transaction.on_commit(lambda: threading.Thread(target=_thread_entry, args=(job.pk,), daemon=True).start())
    return job


def _thread_entry(job_id):
    try:
        run_job(job_id)
    finally:
        close_old_connections()


def claim(job_id) -> bool:
    """Атомарно переводит задачу из «в очереди» в «выполняется»."""
    return bool(ProcessingJob.objects.filter(pk=job_id, status=ProcessingJob.Status.QUEUED).update(
        status=ProcessingJob.Status.RUNNING, started_at=timezone.now(),
    ))


def claim_next() -> ProcessingJob | None:
    for job_id in ProcessingJob.objects.filter(status=ProcessingJob.Status.QUEUED) \
            .order_by('created_at').values_list('pk', flat=True)[:10]:
        if claim(job_id):
            return ProcessingJob.objects.select_related('video').get(pk=job_id)
    return None


def run_job(job_id, claimed=False):
    if not claimed and not claim(job_id):
        return  # задачу уже взял другой обработчик
    job = ProcessingJob.objects.select_related('video').get(pk=job_id)
    handler = HANDLERS.get(job.kind)
    try:
        if handler is None:
            raise MediaError(f'Обработчик «{job.get_kind_display()}» ещё не реализован.')
        handler(job)
    except Exception as exc:  # noqa: BLE001 — любая ошибка задачи должна дойти до пользователя
        message = str(exc) if isinstance(exc, MediaError) else 'Внутренняя ошибка обработки.'
        log.error('Задача %s упала: %s', job_id, traceback.format_exc())
        job.status = ProcessingJob.Status.FAILED
        job.error = f'{message}\n\n{traceback.format_exc()[-2000:]}'
        job.finished_at = timezone.now()
        job.save(update_fields=['status', 'error', 'finished_at'])
        if job.kind == ProcessingJob.Kind.TRANSCODE:
            Video.objects.filter(pk=job.video_id).update(status=Video.Status.ERROR, processing_error=message)
        return
    job.status = ProcessingJob.Status.DONE
    job.finished_at = timezone.now()
    job.metrics = {**job.metrics, 'percent': 100,
                   'seconds': round((job.finished_at - job.started_at).total_seconds(), 1)}
    job.save(update_fields=['status', 'finished_at', 'metrics'])

    next_kind = job.metrics.get('next', NEXT_STEP.get(job.kind))
    if next_kind:
        with transaction.atomic():
            enqueue(Video.objects.get(pk=job.video_id), next_kind)


def _progress_saver(job, scale=99):
    """Колбэк прогресса: сохраняет процент не чаще PROGRESS_SAVE_INTERVAL."""
    last_save = [0.0]

    def on_progress(fraction, stage=None):
        now = time.monotonic()
        if now - last_save[0] < PROGRESS_SAVE_INTERVAL and fraction < 1:
            return
        last_save[0] = now
        job.metrics['percent'] = int(fraction * scale)  # 100 — только после записи результата
        if stage:
            job.metrics['stage'] = stage
        ProcessingJob.objects.filter(pk=job.pk).update(metrics=job.metrics)
    return on_progress


def transcode(job: ProcessingJob):
    """Анализ файла → превью → HLS. Видео становится «готово»."""
    video = job.video
    Video.objects.filter(pk=video.pk).update(status=Video.Status.PROCESSING)
    media = Path(settings.MEDIA_ROOT)
    src = Path(video.file.path)

    info = probe(src)
    job.metrics = {'percent': 0, 'stage': 'анализ', 'source': {
        'width': info.width, 'height': info.height, 'codec': info.video_codec,
        'duration': round(info.duration, 2), 'audio': info.has_audio,
    }}
    if not info.has_audio:
        job.metrics['next'] = None  # распознавать нечего
    job.save(update_fields=['metrics'])

    thumb_rel = video.thumbnail.name
    if not thumb_rel:
        thumb_rel = f'videos/thumbs/{video.uid}.jpg'
        make_thumbnail(src, media / thumb_rel, info.duration)

    hls_rel = f'videos/hls/{video.uid}'
    master = transcode_hls(src, media / hls_rel, info, _progress_saver(job))

    Video.objects.filter(pk=video.pk).update(
        status=Video.Status.READY,
        duration_seconds=round(info.duration),
        thumbnail=thumb_rel,
        hls_path=f'{hls_rel}/{master.name}',
        processing_error='',
        updated_at=timezone.now(),
    )


def recognize_speech(job: ProcessingJob):
    """Whisper → сегменты → субтитры WebVTT и транскрипт для поиска."""
    from apps.ai import asr
    from apps.ai.models import Subtitle

    video = job.video
    language = None if video.speech_language == 'auto' else video.speech_language
    job.metrics = {'percent': 0, 'stage': 'распознавание', 'engine': settings.ASR_ENGINE}
    job.save(update_fields=['metrics'])

    result = asr.transcribe_video(Path(video.file.path), video.duration_seconds or 0, language,
                                  _progress_saver(job))

    sub = Subtitle.objects.filter(video=video, language=result.language).first()
    if sub and sub.is_human_checked:
        # человек уже исправил субтитры — их не трогаем, распознанное сохраняем только в метриках
        job.metrics.update(skipped='субтитры исправлены вручную', segments=len(result.segments))
        return
    sub = sub or Subtitle(video=video, language=result.language)
    sub.source = Subtitle.Source.ASR
    sub.set_segments(result.segments)
    sub.model_version = result.model_version
    sub.confidence = result.confidence
    sub.save()
    # распознанный язык мог отличаться от прежних автосубтитров — убираем устаревшие
    Subtitle.objects.filter(video=video, source=Subtitle.Source.ASR).exclude(pk=sub.pk).delete()

    job.metrics.update(language=result.language, segments=len(result.segments),
                       confidence=result.confidence, model=result.model_version,
                       audio_seconds=round(result.duration, 1),
                       # во сколько раз быстрее реального времени
                       realtime_factor=round(result.duration / result.elapsed, 2) if result.elapsed else None)


def build_glosses(job: ProcessingJob):
    """Русские субтитры → глоссы РЖЯ с таймкодами. Анимацию строит плеер.

    Режим ИИ видео: «автоматический» — дорожка сразу готова; «с проверкой» — ждёт проверки
    человеком; «ручной» — преподаватель загружает видео переводчика, глоссы не строятся.
    """
    from apps.ai import gloss, gloss_llm
    from apps.ai.models import SignTrack, Subtitle

    video = job.video
    force = job.metrics.get('force', False)
    job.metrics = {'percent': 0, 'stage': 'глоссирование', 'force': force}
    if video.ai_mode == Video.AIMode.MANUAL:
        job.metrics['skipped'] = 'ручной режим: сурдоперевод загружает преподаватель'
        return
    sub = Subtitle.objects.filter(video=video, language='ru').exclude(segments=[]).first()
    if sub is None:
        job.metrics['skipped'] = 'нет русских субтитров — сурдоперевод строится по ним'
        return
    track = SignTrack.objects.filter(video=video, is_default=True).first()
    if track and track.edited_manually and not force:
        job.metrics['skipped'] = 'глоссы исправлены вручную'
        return

    job.metrics['stage'] = 'перевод в глоссы (языковая модель)' if gloss_llm.llm.configured() else 'глоссирование'
    job.save(update_fields=['metrics'])
    glosses, metrics, version = gloss_llm.translate(sub.segments, gloss.Dictionary.from_db())
    track = track or SignTrack(video=video, is_default=True)
    track.glosses = glosses
    track.edited_manually = False
    track.model_version = f'{version}/{sub.get_source_display()}'[:64]
    track.status = (SignTrack.Status.READY if video.ai_mode == Video.AIMode.AUTO
                    else SignTrack.Status.REVIEW)
    track.save()
    job.metrics.update(metrics, status=track.get_status_display())


HANDLERS = {
    ProcessingJob.Kind.TRANSCODE: transcode,
    ProcessingJob.Kind.ASR: recognize_speech,
    ProcessingJob.Kind.GLOSS: build_glosses,
}


def requeue_glosses(video: Video, force=False):
    """Пересобрать глоссы после изменения русских субтитров или режима ИИ (без дублей в очереди)."""
    active = video.jobs.filter(kind=ProcessingJob.Kind.GLOSS,
                               status__in=(ProcessingJob.Status.QUEUED, ProcessingJob.Status.RUNNING))
    if video.status == Video.Status.READY and not active.filter(status=ProcessingJob.Status.QUEUED).exists():
        return enqueue(video, ProcessingJob.Kind.GLOSS, **({'force': True} if force else {}))
    return None


def current_job(video: Video) -> ProcessingJob | None:
    return video.jobs.order_by('-created_at').first()
