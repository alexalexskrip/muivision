from django.urls import path

from . import tracking, views

urlpatterns = [
    path('analytics/', views.dashboard, name='analytics'),
    path('analytics/export/<slug:report>.csv', views.export, name='analytics_export'),
    path('analytics/heartbeat/', tracking.heartbeat, name='analytics_heartbeat'),
    path('studio/analytics/', views.teacher_dashboard, name='studio_analytics'),
    path('studio/analytics/<uuid:uid>/', views.video_detail, name='studio_video_analytics'),
]
