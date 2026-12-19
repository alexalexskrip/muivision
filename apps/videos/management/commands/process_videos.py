"""Обработчик очереди видео: `py manage.py process_videos`.

  --once             обработать то, что есть в очереди, и выйти
  --enqueue-missing  поставить в очередь готовые видео без HLS (например, демо-видео)
  --requeue-stuck    вернуть в очередь задачи, зависшие в «выполняется» (после падения процесса)
"""

import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from apps.videos.models import ProcessingJob, Video
from apps.videos.processing import pipeline


class Command(BaseCommand):
    help = 'Обрабатывать очередь видео (транскодирование, далее — ИИ-задачи)'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true')
        parser.add_argument('--enqueue-missing', action='store_true')
        parser.add_argument('--requeue-stuck', action='store_true')
        parser.add_argument('--interval', type=float, default=3.0, help='Пауза между проверками очереди, с')

    def handle(self, *args, once, enqueue_missing, requeue_stuck, interval, **options):
        if requeue_stuck:
            n = ProcessingJob.objects.filter(
                status=ProcessingJob.Status.RUNNING, started_at__lt=timezone.now() - timedelta(hours=2),
            ).update(status=ProcessingJob.Status.QUEUED, started_at=None)
            self.stdout.write(f'Возвращено в очередь: {n}')

        if enqueue_missing:
            busy = ProcessingJob.objects.filter(
                status__in=[ProcessingJob.Status.QUEUED, ProcessingJob.Status.RUNNING]).values('video_id')
            videos = Video.objects.filter(hls_path='').exclude(pk__in=busy)
            for video in videos:
                ProcessingJob.objects.create(video=video, kind=ProcessingJob.Kind.TRANSCODE, metrics={'percent': 0})
            self.stdout.write(f'Поставлено в очередь: {videos.count()}')

        self.stdout.write('Обработчик запущен. Ctrl+C — остановить.' if not once else 'Обработка очереди…')
        try:
            while True:
                close_old_connections()
                job = pipeline.claim_next()
                if job is None:
                    if once:
                        break
                    time.sleep(interval)
                    continue
                self.stdout.write(f'→ {job.get_kind_display()}: {job.video.title}')
                started = time.monotonic()
                pipeline.run_job(job.pk, claimed=True)
                job.refresh_from_db()
                style = self.style.SUCCESS if job.status == ProcessingJob.Status.DONE else self.style.ERROR
                self.stdout.write(style(f'  {job.get_status_display()} за {time.monotonic() - started:.1f} с'))
        except KeyboardInterrupt:
            self.stdout.write('Остановлено.')
