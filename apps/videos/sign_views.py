"""Студия: дорожка сурдоперевода — просмотр и правка глоссов, утверждение."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.accounts.models import AuditLog
from apps.ai import gloss
from apps.ai.models import SignTrack

from .models import ProcessingJob, Video
from .processing import pipeline
from .studio_views import ACTIVE, editor_required, get_editable_video

PER_PAGE = 50


def _segment_windows(segments):
    """Окно реплики: от её начала до начала следующей (последней — +1 с)."""
    windows = []
    for n, seg in enumerate(segments):
        end = float(segments[n + 1]['start']) if n + 1 < len(segments) else float(seg['end']) + 1.0
        windows.append((float(seg['start']), max(end, float(seg['end']))))
    return windows


@editor_required
def editor(request, uid):
    video = get_editable_video(request.user, uid)
    if video.status != Video.Status.READY:
        raise Http404
    sub = video.subtitles.filter(language='ru').exclude(segments=[]).first()
    track = video.sign_tracks.filter(is_default=True).first()
    segments = sub.segments if sub else []
    by_segment = {}
    for g in (track.glosses if track else []):
        by_segment.setdefault(g.get('segment'), []).append(g)

    if request.method == 'POST' and track and sub:
        dictionary = gloss.Dictionary.from_db()
        windows = _segment_windows(segments)
        changed = 0
        for key, value in request.POST.items():
            if not key.startswith('seg-'):
                continue
            try:
                n = int(key[4:])
            except ValueError:
                continue
            if not 0 <= n < len(segments):
                continue
            value = ' '.join(value.split())[:1000]
            if value == gloss.glosses_to_text(by_segment.get(n, [])):
                continue
            new = gloss.text_to_glosses(value, dictionary)
            placed, _speed = gloss.schedule(new, *windows[n])
            for g in placed:
                g['segment'] = n
                g.pop('src_start', None)
                g.pop('duration', None)
            by_segment[n] = placed
            changed += 1
        if changed:
            track.glosses = [g for n in sorted(k for k in by_segment if k is not None) for g in by_segment[n]]
            track.edited_manually = True
            track.save(update_fields=['glosses', 'edited_manually', 'updated_at'])
            AuditLog.log(request.user, 'glosses_edit', video, request, segments=changed)
            messages.success(request, f'Глоссы исправлены в {changed} репл.')
        else:
            messages.info(request, 'Изменений нет.')
        return redirect(f'{reverse("studio_sign", kwargs={"uid": video.uid})}?page={request.POST.get("page", 1)}')

    page = Paginator(range(len(segments)), PER_PAGE).get_page(request.GET.get('page'))
    rows = []
    for n in page.object_list:
        glosses = by_segment.get(n, [])
        rows.append({'n': n, 'seg': segments[n], 'glosses': glosses, 'text': gloss.glosses_to_text(glosses)})

    job = video.jobs.filter(kind=ProcessingJob.Kind.GLOSS).order_by('-created_at').first()
    return render(request, 'studio/sign.html', {
        'video': video, 'sub': sub, 'track': track, 'rows': rows, 'page_obj': page,
        'job': job, 'busy': bool(job and job.status in ACTIVE),
        'metrics': job.metrics if job and job.status == ProcessingJob.Status.DONE else {},
    })


@editor_required
@require_POST
def approve(request, uid):
    """Утвердить дорожку (режим «с проверкой человеком»): после этого её видят студенты."""
    video = get_editable_video(request.user, uid)
    track = video.sign_tracks.filter(is_default=True).first()
    if track is None or not track.glosses:
        raise Http404
    track.status = SignTrack.Status.READY
    track.save(update_fields=['status', 'updated_at'])
    AuditLog.log(request.user, 'sign_track_approve', video, request)
    messages.success(request, 'Сурдоперевод утверждён и доступен студентам.')
    return redirect('studio_sign', uid=video.uid)


@editor_required
@require_POST
def rebuild(request, uid):
    """Пересобрать глоссы из текущих русских субтитров (ручные правки будут заменены)."""
    video = get_editable_video(request.user, uid)
    if pipeline.requeue_glosses(video, force=True):
        AuditLog.log(request.user, 'glosses_rebuild', video, request)
        messages.info(request, 'Глоссы пересобираются из субтитров.')
    else:
        messages.info(request, 'Пересборка уже в очереди.')
    return redirect('studio_sign', uid=video.uid)
