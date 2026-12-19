"""Служебные запросы плеера: субтитры, сохранение позиции просмотра, закладки по таймкодам."""

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from apps.ai.vtt import segments_to_vtt

from . import selectors
from .models import Bookmark, Progress

WATCHED_THRESHOLD = 0.9  # досмотрено, если позиция ≥ 90 % длительности
MAX_NOTE = 255


def _seconds(value, limit=None):
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return None
    if n < 0 or (limit and n > limit):
        return None
    return n


@require_GET
def subtitles(request, uid, lang):
    video, _ = selectors.get_visible_video(request.user, uid)
    sub = get_object_or_404(video.subtitles, language=lang)
    if sub.segments:
        body = segments_to_vtt(sub.segments)
    elif sub.vtt_file:
        body = sub.vtt_file.read().decode('utf-8')
    else:
        body = 'WEBVTT\n'
    resp = HttpResponse(body, content_type='text/vtt; charset=utf-8')
    resp['Cache-Control'] = 'private, max-age=60'
    return resp


@require_GET
def sign_track(request, uid):
    """Дорожка сурдоперевода для аватара: компактные глоссы и анимации жестов, заданные в словаре.

    Жесты без своей анимации аватар строит сам (условная анимация по глоссу).
    """
    from apps.ai.models import Gesture

    video, _ = selectors.get_visible_video(request.user, uid)
    track = selectors.visible_sign_track(request.user, video)
    if track is None:
        raise Http404
    glosses = [[round(g['start'], 3), round(g['end'], 3), g['gloss'], g.get('kind', 'sign'), int(bool(g.get('q')))]
               for g in track.glosses]
    used = {g[2] for g in glosses if g[3] == 'sign' or g[3] == 'marker'}
    animations = dict(Gesture.objects.filter(gloss__in=used).exclude(animation={})
                      .values_list('gloss', 'animation'))
    resp = JsonResponse({'status': track.status, 'version': track.model_version,
                         'updated': track.updated_at.isoformat(), 'glosses': glosses,
                         'animations': animations})
    resp['Cache-Control'] = 'private, max-age=60'
    return resp


@require_POST
def save_progress(request, uid):
    """Вызывается плеером каждые 10 с, на паузе, перемотке и при уходе со страницы (sendBeacon)."""
    if not request.user.is_authenticated:
        return HttpResponse(status=204)  # гостю прогресс не сохраняем
    video, _ = selectors.get_visible_video(request.user, uid)
    duration = video.duration_seconds or 0
    position = _seconds(request.POST.get('position'), duration + 5 if duration else None)
    if position is None:
        return JsonResponse({'error': 'Неверная позиция.'}, status=400)

    progress, _ = Progress.objects.get_or_create(user=request.user, video=video)
    progress.current_position_seconds = min(position, duration) if duration else position
    ended = request.POST.get('ended') == '1'
    if ended or (duration and position >= duration * WATCHED_THRESHOLD):
        progress.status = Progress.Status.WATCHED
    progress.save()
    return JsonResponse({'position': progress.current_position_seconds, 'status': progress.status})


@login_required
@require_POST
def add_bookmark(request, uid):
    video, _ = selectors.get_visible_video(request.user, uid)
    position = _seconds(request.POST.get('position'), video.duration_seconds or None)
    if position is None:
        return JsonResponse({'error': 'Неверный таймкод.'}, status=400)
    if Bookmark.objects.filter(user=request.user, video=video).count() >= 100:
        return JsonResponse({'error': 'Не больше 100 закладок на видео.'}, status=400)
    note = ' '.join(request.POST.get('note', '').split())[:MAX_NOTE]
    bm = Bookmark.objects.create(user=request.user, video=video, position_seconds=position, note=note)
    return JsonResponse(bookmark_json(bm), status=201)


@login_required
@require_POST
def delete_bookmark(request, pk):
    get_object_or_404(Bookmark, pk=pk, user=request.user).delete()
    return HttpResponse(status=204)


def bookmark_json(bm: Bookmark):
    return {'id': bm.pk, 'position': bm.position_seconds, 'note': bm.note}
