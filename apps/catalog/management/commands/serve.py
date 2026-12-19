"""Запуск сайта на сервере через waitress (Windows и Linux), без runserver."""

from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Запускает сайт WSGI-сервером waitress: py manage.py serve --host 0.0.0.0 --port 8000'

    def add_arguments(self, parser):
        parser.add_argument('--host', default='0.0.0.0')
        parser.add_argument('--port', type=int, default=8000)
        parser.add_argument('--threads', type=int, default=8)

    def handle(self, *args, host, port, threads, **opts):
        from waitress import serve

        from config.wsgi import application

        mode = 'разработка (DEBUG)' if settings.DEBUG else 'сервер'
        files = 'сайт сам раздаёт /static/ и /media/' if settings.SERVE_FILES else 'файлы раздаёт nginx'
        self.stdout.write(f'MUIVision: http://{host}:{port}/ — режим: {mode}; {files}; '
                          f'обработка видео: {settings.VIDEO_PROCESSING_MODE}; '
                          f'глоссы: {settings.GLOSS_ENGINE}. Остановить — Ctrl+C.')
        self.stdout.flush()  # строка запуска сразу в журнале службы
        serve(application, host=host, port=port, threads=threads,
              max_request_body_size=64 * 1024 * 1024,   # части загрузки — по 5 МБ
              channel_timeout=300, ident='MUIVision')
