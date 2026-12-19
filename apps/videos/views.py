from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import F
from django.views.generic import ListView, TemplateView

from . import selectors
from .models import Bookmark, Playlist, Progress, Subscription, Video


class VideoDetailView(TemplateView):
    """Страница просмотра с плеером и окном сурдоперевода."""

    template_name = 'videos/detail.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        video, preview = selectors.get_visible_video(user, kwargs['uid'])
        view_token = ''
        if not preview:
            from apps.analytics.tracking import start_view
            Video.objects.filter(pk=video.pk).update(views_count=F('views_count') + 1)
            view_token = start_view(self.request, video)

        related = selectors.base().exclude(pk=video.pk)
        if video.lesson_id:
            related = related.filter(lesson__course=video.lesson.course)
        elif video.category_id:
            related = related.filter(category=video.category)

        progress = bookmarks = None
        if user.is_authenticated:
            progress = Progress.objects.filter(user=user, video=video).first()
            bookmarks = Bookmark.objects.filter(user=user, video=video)

        subtitles = sorted(video.subtitles.exclude(segments=[]), key=lambda s: s.language != 'ru')
        ctx.update(
            video=video, preview=preview,
            related=related.order_by('-published_at')[:8],
            subtitles=subtitles,
            transcript=subtitles[0] if subtitles else None,
            progress=progress, bookmarks=bookmarks,
            resume_at=self._resume_position(video, progress),
            sign_track=selectors.visible_sign_track(user, video),
            signer_url=selectors.signer_url(video),
            view_token=view_token,
        )
        return ctx

    @staticmethod
    def _resume_position(video, progress):
        """Продолжить с места остановки, если смотрели больше 5 с и не досмотрели до конца."""
        if not progress or not video.duration_seconds:
            return 0
        pos = progress.current_position_seconds
        if pos < 5 or pos > video.duration_seconds * 0.95:
            return 0
        return pos


class HistoryView(LoginRequiredMixin, ListView):
    template_name = 'videos/history.html'
    context_object_name = 'items'
    paginate_by = 24

    def get_queryset(self):
        return (Progress.objects.filter(user=self.request.user, video__in=Video.objects.published())
                .select_related('video__uploaded_by', 'video__lesson__course').order_by('-last_watched_at'))


class SubscriptionsView(LoginRequiredMixin, TemplateView):
    template_name = 'videos/subscriptions.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        subs = Subscription.objects.filter(user=self.request.user).select_related('course__teacher')
        ctx['subscriptions'] = subs
        ctx['videos'] = (selectors.base().filter(lesson__course__in=[s.course_id for s in subs])
                         .order_by('-published_at')[:24])
        return ctx


class PlaylistsView(LoginRequiredMixin, ListView):
    template_name = 'videos/playlists.html'
    context_object_name = 'playlists'

    def get_queryset(self):
        return Playlist.objects.filter(owner=self.request.user).prefetch_related('videos')
