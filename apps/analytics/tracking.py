"""Учёт просмотров: запись создаётся сервером, плеер дополняет её по подписанному токену."""

from django.core import signing
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import VideoView

SALT = 'analytics.view'
MAX_DELTA = 120          # больше 2 минут «просмотра» между отправками не засчитываем
TOKEN_MAX_AGE = 60 * 60 * 12


def start_view(request, video):
    view = VideoView.objects.create(
        video=video, user=request.user if request.user.is_authenticated else None,
        date=timezone.localdate(),
    )
    return signing.dumps(view.pk, salt=SALT)


def _int(value, default=0):
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return default


@csrf_exempt  # запрос подтверждается подписанным токеном просмотра, а не cookie; работает и для гостей
@require_POST
def heartbeat(request):
    """Плеер присылает: прирост просмотренного времени, позицию, включены ли сурдоперевод и субтитры."""
    try:
        pk = signing.loads(request.POST.get('token', ''), salt=SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return HttpResponse(status=400)
    view = VideoView.objects.select_related('video').filter(pk=pk).first()
    if view is None:
        return HttpResponse(status=404)
    duration = view.video.duration_seconds or 0
    delta = min(_int(request.POST.get('watched')), MAX_DELTA)
    position = _int(request.POST.get('position'))
    if duration:
        position = min(position, duration)
        # просмотренное время ограничено: не больше трёх длительностей (пересмотр фрагментов)
        delta = min(delta, max(0, duration * 3 - view.watched_seconds))
    view.watched_seconds += delta
    view.max_position = max(view.max_position, position)
    view.sign_on = view.sign_on or request.POST.get('sign') == '1'
    view.captions_on = view.captions_on or request.POST.get('captions') == '1'
    view.save(update_fields=['watched_seconds', 'max_position', 'sign_on', 'captions_on'])
    return HttpResponse(status=204)
