"""Кабинет преподавателя («Студия»): загрузка, список своих видео, статусы, редактирование."""

import shutil
from datetime import timedelta
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.models import AuditLog
from apps.accounts.permissions import role_required

from .forms import VideoEditForm, VideoUploadForm, validate_video_name_and_size
from .models import ProcessingJob, UploadSession, Video
from .processing import pipeline

teacher_required = role_required('teacher', 'admin')
# правка субтитров и глоссов: автор видео или модератор
editor_required = role_required('teacher', 'moderator', 'admin')


def own_videos(user):
    qs = Video.objects.select_related('lesson__course', 'category')
    return qs if user.role == 'admin' else qs.filter(uploaded_by=user)


def get_own_video(user, uid):
    return get_object_or_404(own_videos(user), uid=uid)


def get_editable_video(user, uid):
    qs = Video.objects.select_related('lesson__course', 'category', 'uploaded_by')
    if not user.is_moderator:
        qs = qs.filter(uploaded_by=user)
    return get_object_or_404(qs, uid=uid)


ACTIVE = (ProcessingJob.Status.QUEUED, ProcessingJob.Status.RUNNING)


def job_state(video, job=None):
    """Состояние обработки для списка и автообновления.

    status/percent — транскодирование (видео доступно или нет);
    ai_* — шаги ИИ после него (распознавание речи и далее): идут в фоне, видео уже смотрится.
    """
    job = job or pipeline.current_job(video)
    metrics = job.metrics if job else {}
    ai = job if job and job.kind != ProcessingJob.Kind.TRANSCODE else None
    ai_busy = bool(ai and ai.status in ACTIVE)
    ai_text = ''
    if ai_busy:
        ai_text = (f'{ai.get_kind_display()}: {metrics.get("percent", 0)} %' if ai.status == ProcessingJob.Status.RUNNING
                   else f'{ai.get_kind_display()}: в очереди')
    return {
        'uid': str(video.uid),
        'status': video.status,
        'status_display': video.get_status_display(),
        'percent': 100 if video.status == Video.Status.READY else metrics.get('percent', 0),
        'stage': metrics.get('stage', '') if not ai else '',
        'error': video.processing_error,
        'busy': video.status in (Video.Status.UPLOADED, Video.Status.PROCESSING) or ai_busy,
        'ai_text': ai_text,
        'ai_failed': ai.get_kind_display() if ai and ai.status == ProcessingJob.Status.FAILED else '',
    }


# ---------- Загрузка ----------

@teacher_required
def upload(request):
    if request.method == 'POST':
        form = VideoUploadForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            video = _create_video(request, form)
            messages.success(request, f'Видео «{video.title}» загружено и поставлено в обработку.')
            return redirect('studio')
    else:
        # «Загрузить» со страницы курса подставляет урок
        form = VideoUploadForm(user=request.user, initial={'lesson': request.GET.get('lesson') or None})
    return render(request, 'studio/upload.html', {
        'form': form,
        'chunk_size': settings.UPLOAD_CHUNK_SIZE,
        'max_size': settings.VIDEO_MAX_UPLOAD_SIZE,
        'allowed': settings.VIDEO_ALLOWED_EXTENSIONS,
    })


@transaction.atomic
def _create_video(request, form):
    video = form.save(commit=False)
    video.uploaded_by = request.user
    video.is_published = form.cleaned_data['publish']
    video.moderation_status = Video.Moderation.PENDING
    session = form.cleaned_data.get('session')
    if session:
        ext = session.extension
        rel = f'videos/original/{video.uid}.{ext}'
        dest = Path(settings.MEDIA_ROOT) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(session.tmp_path, dest)
        video.file.name = rel
        session.delete()
    else:
        video.file = form.cleaned_data['file']
    video.save()
    form.save_tags(video)
    pipeline.enqueue(video)
    AuditLog.log(request.user, 'video_upload', video, request, title=video.title)
    return video


# ---------- API загрузки по частям ----------

def _session_json(s: UploadSession):
    return {'upload_id': str(s.id), 'received': s.received, 'size': s.size,
            'chunk_size': settings.UPLOAD_CHUNK_SIZE}


@teacher_required
@require_POST
def upload_init(request):
    """Начать загрузку или продолжить незавершённую (по отпечатку файла)."""
    filename = request.POST.get('filename', '')[:255]
    fingerprint = request.POST.get('fingerprint', '')[:255]
    try:
        size = int(request.POST.get('size', '0'))
        validate_video_name_and_size(filename, size)
    except (ValueError, forms.ValidationError) as exc:
        message = exc.messages[0] if isinstance(exc, forms.ValidationError) else 'Неверный размер файла.'
        return JsonResponse({'error': message}, status=400)

    _cleanup_stale_sessions()
    session = None
    if fingerprint:
        session = UploadSession.objects.filter(user=request.user, fingerprint=fingerprint, size=size).first()
        if session and session.tmp_path.exists():
            # сверяем фактический размер куска на диске (мог оборваться посреди записи)
            actual = session.tmp_path.stat().st_size
            if actual != session.received:
                session.received = min(actual, session.size)
                session.save(update_fields=['received', 'updated_at'])
        elif session:
            session.delete()
            session = None
    if session is None:
        session = UploadSession.objects.create(user=request.user, filename=filename, size=size,
                                               fingerprint=fingerprint)
        session.tmp_path.parent.mkdir(parents=True, exist_ok=True)
        session.tmp_path.touch()
    return JsonResponse(_session_json(session))


@teacher_required
@require_POST
def upload_chunk(request, upload_id):
    session = get_object_or_404(UploadSession, pk=upload_id, user=request.user)
    chunk = request.FILES.get('chunk')
    try:
        offset = int(request.POST.get('offset', '-1'))
    except ValueError:
        offset = -1
    if chunk is None:
        return JsonResponse({'error': 'Нет данных.'}, status=400)
    if offset != session.received:
        # клиент и сервер разошлись (обрыв связи) — клиент продолжит с received
        return JsonResponse({**_session_json(session), 'error': 'offset'}, status=409)
    if chunk.size > settings.UPLOAD_CHUNK_SIZE or session.received + chunk.size > session.size:
        return JsonResponse({'error': 'Слишком большой фрагмент.'}, status=400)

    with open(session.tmp_path, 'ab') as fh:
        fh.truncate(session.received)  # отбрасываем недописанный хвост прошлой попытки
        for part in chunk.chunks():
            fh.write(part)
    session.received += chunk.size
    session.save(update_fields=['received', 'updated_at'])
    return JsonResponse(_session_json(session))


def _cleanup_stale_sessions():
    limit = timezone.now() - timedelta(hours=settings.UPLOAD_SESSION_TTL_HOURS)
    for s in UploadSession.objects.filter(updated_at__lt=limit):
        s.delete()


# ---------- Мои видео ----------

@teacher_required
def studio(request):
    qs = own_videos(request.user).order_by('-created_at')
    status = request.GET.get('status', '')
    if status in Video.Status.values:
        qs = qs.filter(status=status)
    page = Paginator(qs, 20).get_page(request.GET.get('page'))
    jobs = {}
    for job in ProcessingJob.objects.filter(video__in=page.object_list).order_by('created_at'):
        jobs[job.video_id] = job  # последняя задача по каждому видео
    rows = [(v, job_state(v, jobs.get(v.pk))) for v in page.object_list]
    return render(request, 'studio/list.html', {
        'rows': rows, 'page_obj': page, 'status': status, 'statuses': Video.Status.choices,
        'busy': any(s['busy'] for _, s in rows),
    })


@teacher_required
@require_GET
def studio_status(request):
    """Статусы обработки для автообновления списка: ?uid=...&uid=..."""
    uids = request.GET.getlist('uid')[:50]
    videos = own_videos(request.user).filter(uid__in=uids)
    return JsonResponse({'videos': [job_state(v) for v in videos]})


@teacher_required
def edit(request, uid):
    video = get_own_video(request.user, uid)
    if request.method == 'POST':
        form = VideoEditForm(request.POST, request.FILES, instance=video, user=request.user)
        if form.is_valid():
            video = form.save(commit=False)
            video.is_published = form.cleaned_data['publish']
            if form.cleaned_data.get('signer_file'):
                video.signer_file = form.cleaned_data['signer_file']
            if video.is_published and not video.published_at and video.moderation_status == Video.Moderation.APPROVED:
                video.published_at = timezone.now()
            video.save()
            form.save_tags(video)
            if 'ai_mode' in form.changed_data:
                _apply_ai_mode(video)
            AuditLog.log(request.user, 'video_edit', video, request, fields=form.changed_data)
            messages.success(request, 'Изменения сохранены.')
            return redirect('studio')
    else:
        form = VideoEditForm(instance=video, user=request.user)
    return render(request, 'studio/edit.html', {'form': form, 'video': video, 'state': job_state(video),
                                                'jobs': video.jobs.order_by('-created_at')[:10],
                                                'reviews': video.reviews.select_related('moderator')[:5]})


def _apply_ai_mode(video):
    """Режим ИИ определяет статус дорожки: авто — сразу готова, с проверкой — ждёт проверки."""
    from apps.ai.models import SignTrack
    track = video.sign_tracks.filter(is_default=True).first()
    if video.ai_mode == Video.AIMode.MANUAL:
        return
    if track is None:
        pipeline.requeue_glosses(video)
    elif video.ai_mode == Video.AIMode.SEMI and track.status == SignTrack.Status.READY:
        track.status = SignTrack.Status.REVIEW
        track.save(update_fields=['status', 'updated_at'])
    elif video.ai_mode == Video.AIMode.AUTO and track.status == SignTrack.Status.REVIEW:
        track.status = SignTrack.Status.READY
        track.save(update_fields=['status', 'updated_at'])


@teacher_required
@require_POST
def delete(request, uid):
    video = get_own_video(request.user, uid)
    title = video.title
    AuditLog.log(request.user, 'video_delete', video, request, title=title)
    video.delete()
    messages.success(request, f'Видео «{title}» удалено.')
    return redirect('studio')


@teacher_required
@require_POST
def retry(request, uid):
    video = get_own_video(request.user, uid)
    if video.status != Video.Status.ERROR:
        raise Http404
    pipeline.enqueue(video)
    messages.info(request, 'Видео снова поставлено в обработку.')
    return redirect(request.POST.get('next') or reverse('studio'))


@teacher_required
@require_POST
def rerun_asr(request, uid):
    """Распознать речь заново (после сбоя или смены языка). Исправленные вручную субтитры не перезаписываются."""
    video = get_own_video(request.user, uid)
    if video.status != Video.Status.READY:
        raise Http404
    if video.jobs.filter(kind=ProcessingJob.Kind.ASR, status__in=ACTIVE).exists():
        messages.info(request, 'Распознавание уже идёт.')
    else:
        pipeline.enqueue(video, ProcessingJob.Kind.ASR)
        AuditLog.log(request.user, 'asr_rerun', video, request)
        messages.info(request, 'Распознавание речи запущено. Субтитры обновятся через несколько минут.')
    return redirect(request.POST.get('next') or reverse('studio'))


@teacher_required
@require_POST
def resubmit(request, uid):
    """Отправить исправленное видео на повторную проверку."""
    from .moderation import resubmit as do_resubmit
    video = get_own_video(request.user, uid)
    if do_resubmit(video, request.user, request.POST.get('note', '')[:500], request):
        messages.success(request, 'Видео отправлено на повторную проверку.')
    else:
        messages.info(request, 'Видео уже на проверке или одобрено.')
    return redirect('studio_edit', uid=video.uid)


@teacher_required
@require_POST
def toggle_publish(request, uid):
    video = get_own_video(request.user, uid)
    video.is_published = not video.is_published
    if video.is_published and not video.published_at and video.moderation_status == Video.Moderation.APPROVED:
        video.published_at = timezone.now()
    video.save(update_fields=['is_published', 'published_at', 'updated_at'])
    AuditLog.log(request.user, 'video_publish' if video.is_published else 'video_unpublish', video, request)
    messages.success(request, 'Видео опубликовано.' if video.is_published else 'Видео снято с публикации.')
    return redirect('studio')
