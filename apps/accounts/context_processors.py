from .models import Notification


def badges(request):
    """Счётчики в шапке и меню: непрочитанные уведомления, очередь модерации."""
    user = request.user
    if not user.is_authenticated:
        return {}
    ctx = {'unread_notifications': Notification.objects.filter(user=user, is_read=False).count()}
    if user.is_moderator:
        from apps.videos.moderation import queue_counts
        ctx['moderation_counts'] = queue_counts()
    return ctx
