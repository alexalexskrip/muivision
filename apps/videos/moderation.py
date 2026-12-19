"""Модерация контента: решения модератора, уведомления, повторная отправка на проверку."""

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AuditLog, Notification, User

from .models import ModerationReview, Video


def pending_videos():
    """Ждут решения: обработаны и ещё не проверены (старые — первыми)."""
    return Video.objects.filter(moderation_status=Video.Moderation.PENDING, status=Video.Status.READY)


def pending_sign_tracks():
    from apps.ai.models import SignTrack
    return SignTrack.objects.filter(status=SignTrack.Status.REVIEW, is_default=True).exclude(glosses=[])


def queue_counts():
    videos = pending_videos().count()
    signs = pending_sign_tracks().exclude(video__moderation_status=Video.Moderation.PENDING).count()
    return {'videos': videos, 'signs': signs, 'total': videos + signs}


def moderators():
    return User.objects.filter(role__in=[User.Role.MODERATOR, User.Role.ADMIN], is_active=True)


NOTICE = {
    ModerationReview.Decision.APPROVED: 'Видео «{title}» одобрено модератором',
    ModerationReview.Decision.NEEDS_FIX: 'Видео «{title}» требует исправлений: {comment}',
    ModerationReview.Decision.REJECTED: 'Видео «{title}» отклонено: {comment}',
}
STATUS = {
    ModerationReview.Decision.APPROVED: Video.Moderation.APPROVED,
    ModerationReview.Decision.NEEDS_FIX: Video.Moderation.NEEDS_FIX,
    ModerationReview.Decision.REJECTED: Video.Moderation.REJECTED,
}


@transaction.atomic
def decide(video, moderator, decision, comment='', approve_sign=False, request=None):
    """Решение модератора: статус видео, дорожка сурдоперевода, уведомление автору, журнал."""
    from apps.ai.models import SignTrack

    track = None
    if approve_sign and decision == ModerationReview.Decision.APPROVED:
        track = pending_sign_tracks().filter(video=video).first()
    review = ModerationReview.objects.create(video=video, moderator=moderator, decision=decision,
                                             comment=comment.strip(), sign_approved=track is not None)
    video.moderation_status = STATUS[decision]
    fields = ['moderation_status', 'updated_at']
    if decision == ModerationReview.Decision.APPROVED and video.is_published and not video.published_at:
        video.published_at = timezone.now()
        fields.append('published_at')
    video.save(update_fields=fields)
    if track is not None:
        track.status = SignTrack.Status.READY
        track.save(update_fields=['status', 'updated_at'])

    short = comment.strip().replace('\n', ' ')
    short = short if len(short) <= 120 else short[:119] + '…'
    text = NOTICE[decision].format(title=video.title, comment=short)
    if track is not None:
        text += ' вместе с сурдопереводом'
    if video.uploaded_by_id != moderator.pk:
        Notification.send(video.uploaded_by, text, reverse('studio_edit', args=[video.uid]), kind='moderation')
    AuditLog.log(moderator, f'moderation_{decision}', video, request, comment=review.comment,
                 sign_approved=review.sign_approved)
    return review


@transaction.atomic
def approve_sign_only(video, moderator, request=None):
    """Утвердить дорожку сурдоперевода у уже одобренного видео (режим «с проверкой человеком»)."""
    return decide(video, moderator, ModerationReview.Decision.APPROVED,
                  comment='Сурдоперевод проверен', approve_sign=True, request=request)


@transaction.atomic
def resubmit(video, user, note='', request=None):
    """Автор исправил замечания и отправляет видео на повторную проверку."""
    if video.moderation_status not in (Video.Moderation.NEEDS_FIX, Video.Moderation.REJECTED):
        return False
    video.moderation_status = Video.Moderation.PENDING
    video.save(update_fields=['moderation_status', 'updated_at'])
    text = f'Повторная проверка: «{video.title}»' + (f' — {note.strip()[:100]}' if note.strip() else '')
    Notification.send(moderators().exclude(pk=user.pk), text,
                      reverse('moderation_review', args=[video.uid]), kind='resubmit')
    AuditLog.log(user, 'moderation_resubmit', video, request, note=note.strip())
    return True
