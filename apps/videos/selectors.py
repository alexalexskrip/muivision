"""Подборки видео для главной страницы и разделов (по макету: «Рекомендуем», «Популярное», «Лекции университета»)."""

from django.db.models import Q
from django.http import Http404

from .models import Progress, Video


def can_preview(user, video) -> bool:
    """Автор, модераторы и администраторы видят неопубликованное видео."""
    return bool(user.is_authenticated and (
        video.uploaded_by_id == user.pk or user.is_moderator or user.role == 'admin'))


def visible_sign_track(user, video):
    """Дорожка сурдоперевода для показа: готовая — всем, на проверке — автору и модераторам."""
    from apps.ai.models import SignTrack
    track = video.sign_tracks.filter(is_default=True).exclude(glosses=[]).first()
    if track is None:
        return None
    if track.status == SignTrack.Status.READY:
        return track
    if track.status == SignTrack.Status.REVIEW and can_preview(user, video):
        return track
    return None


def signer_url(video):
    """Ручной режим: видео живого сурдопереводчика показывается в окне сурдоперевода вместо аватара."""
    if video.ai_mode == Video.AIMode.MANUAL and video.signer_file:
        return video.signer_file.url
    return ''


def get_visible_video(user, uid) -> tuple[Video, bool]:
    """Видео, доступное пользователю, и признак предпросмотра (не опубликовано). Иначе 404."""
    video = base().filter(uid=uid).first()
    if video is not None:
        return video, False
    video = Video.objects.for_cards().filter(uid=uid).first()
    if video is None or not can_preview(user, video):
        raise Http404
    return video, True


def base():
    return Video.objects.published().for_cards()


def latest(limit=10):
    return base().order_by('-published_at')[:limit]


def popular(limit=8):
    return base().order_by('-views_count', '-published_at')[:limit]


def university_lectures(limit=8):
    """Лекции курсов университета (видео, привязанные к урокам)."""
    return base().filter(lesson__isnull=False).order_by('-published_at')[:limit]


def recommended(user, limit=8):
    """Простые рекомендации.

    Для вошедшего пользователя: непросмотренные видео из курсов, на которые он подписан,
    и из категорий, которые он уже смотрел; если таких мало — дополняем новыми.
    Для гостя — новые видео.
    """
    qs = base()
    if not user.is_authenticated:
        return list(qs.order_by('-published_at')[:limit])

    watched = Progress.objects.filter(user=user, status=Progress.Status.WATCHED).values('video_id')
    seen_categories = Video.objects.filter(progress__user=user).values('category_id')
    seen_course_categories = Video.objects.filter(progress__user=user).values('lesson__course__categories')

    interest = (
        Q(lesson__course__subscribers__user=user)
        | Q(category__in=seen_categories)
        | Q(lesson__course__categories__in=seen_course_categories)
    )
    picks = list(
        qs.filter(interest).exclude(pk__in=watched).distinct().order_by('-views_count', '-published_at')[:limit]
    )
    if len(picks) < limit:
        taken = [v.pk for v in picks]
        picks += list(
            qs.exclude(pk__in=taken).exclude(pk__in=watched).order_by('-published_at')[:limit - len(picks)]
        )
    return picks
