from django.urls import path

from . import moderation_views, player_views, sign_views, studio_views, subtitle_views, views

urlpatterns = [
    path('watch/<uuid:uid>/', views.VideoDetailView.as_view(), name='video_detail'),
    path('watch/<uuid:uid>/subtitles/<slug:lang>.vtt', player_views.subtitles, name='video_subtitles'),
    path('studio/<uuid:uid>/asr/', studio_views.rerun_asr, name='studio_asr'),
    path('studio/<uuid:uid>/sign/', sign_views.editor, name='studio_sign'),
    path('studio/<uuid:uid>/sign/approve/', sign_views.approve, name='studio_sign_approve'),
    path('studio/<uuid:uid>/sign/rebuild/', sign_views.rebuild, name='studio_sign_rebuild'),
    path('studio/<uuid:uid>/subtitles/', subtitle_views.editor, name='studio_subtitles'),
    path('studio/<uuid:uid>/subtitles/upload/', subtitle_views.upload, name='studio_subtitles_upload'),
    path('studio/<uuid:uid>/subtitles/download/<slug:lang>.<slug:fmt>', subtitle_views.download,
         name='studio_subtitles_download'),
    path('watch/<uuid:uid>/progress/', player_views.save_progress, name='video_progress'),
    path('watch/<uuid:uid>/sign.json', player_views.sign_track, name='video_sign_track'),
    path('watch/<uuid:uid>/bookmarks/', player_views.add_bookmark, name='bookmark_add'),
    path('bookmarks/<int:pk>/delete/', player_views.delete_bookmark, name='bookmark_delete'),
    path('history/', views.HistoryView.as_view(), name='history'),
    path('subscriptions/', views.SubscriptionsView.as_view(), name='subscriptions'),
    path('playlists/', views.PlaylistsView.as_view(), name='playlists'),

    # Модерация
    path('moderation/', moderation_views.queue, name='moderation'),
    path('moderation/<uuid:uid>/', moderation_views.review, name='moderation_review'),
    path('moderation/<uuid:uid>/sign/', moderation_views.approve_sign, name='moderation_approve_sign'),

    # Студия преподавателя
    path('studio/<uuid:uid>/resubmit/', studio_views.resubmit, name='studio_resubmit'),
    path('studio/', studio_views.studio, name='studio'),
    path('studio/status/', studio_views.studio_status, name='studio_status'),
    path('studio/upload/', studio_views.upload, name='video_upload'),
    path('studio/upload/init/', studio_views.upload_init, name='upload_init'),
    path('studio/upload/<uuid:upload_id>/chunk/', studio_views.upload_chunk, name='upload_chunk'),
    path('studio/<uuid:uid>/edit/', studio_views.edit, name='studio_edit'),
    path('studio/<uuid:uid>/delete/', studio_views.delete, name='studio_delete'),
    path('studio/<uuid:uid>/retry/', studio_views.retry, name='studio_retry'),
    path('studio/<uuid:uid>/publish/', studio_views.toggle_publish, name='studio_publish'),
]
