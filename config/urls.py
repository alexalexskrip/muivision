from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = 'MUIVision — администрирование'
admin.site.site_title = 'MUIVision'
admin.site.index_title = 'Управление видеохостингом'

urlpatterns = [
    path('admin/', admin.site.urls),
    path('accounts/', include('apps.accounts.urls')),
    path('', include('apps.videos.urls')),
    path('', include('apps.ai.urls')),
    path('', include('apps.analytics.urls')),
    path('', include('apps.catalog.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
elif settings.SERVE_FILES:
    # Тестовый сервер без nginx: статика из STATIC_ROOT (collectstatic) и загруженные видео
    from django.urls import re_path
    from django.views.static import serve

    urlpatterns += [
        re_path(r'^static/(?P<path>.*)$', serve, {'document_root': settings.STATIC_ROOT}),
        re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
    ]
