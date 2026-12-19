"""Тесты загрузки и обработки видео. Используют настоящий FFmpeg на коротком сгенерированном ролике."""

import shutil
import subprocess
import tempfile
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.catalog.models import Lesson
from apps.videos.models import ProcessingJob, UploadSession, Video
from apps.videos.processing.ffmpeg import pick_renditions, probe

HAS_FFMPEG = shutil.which(settings.FFMPEG_BINARY) is not None
TMP = Path(tempfile.mkdtemp(prefix='muiv_test_'))


def make_clip(path: Path, seconds=3, size='1280x720'):
    subprocess.run([
        settings.FFMPEG_BINARY, '-y', '-v', 'error',
        '-f', 'lavfi', '-i', f'testsrc=size={size}:rate=25:duration={seconds}',
        '-f', 'lavfi', '-i', f'sine=frequency=440:duration={seconds}',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(path),
    ], check=True)


@override_settings(MEDIA_ROOT=TMP / 'media', UPLOAD_TMP_DIR=TMP / 'uploads', VIDEO_PROCESSING_MODE='sync',
                   UPLOAD_CHUNK_SIZE=64 * 1024, ASR_ENGINE='stub')
class UploadProcessingTest(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not HAS_FFMPEG:
            raise cls.failureException('FFmpeg не найден — тесты обработки требуют FFmpeg')
        cls.clip = TMP / 'clip.mp4'
        if not cls.clip.exists():
            make_clip(cls.clip)
        cls.clip_bytes = cls.clip.read_bytes()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TMP, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.other_teacher = User.objects.get(email='kuznetsova@muiv.ru')
        cls.student = User.objects.get(email='student1@muiv.ru')
        cls.lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()

    def meta(self, **over):
        data = {'title': 'Тестовая лекция', 'description': 'Описание', 'lesson': self.lesson.pk,
                'category': '', 'ai_mode': 'auto', 'tags_text': 'Лекция, SQL', 'publish': 'on'}
        data.update(over)
        return data

    def upload_simple(self, content=None, name='lecture.mp4', **over):
        self.client.force_login(self.teacher)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('video_upload'), {
                **self.meta(**over), 'file': SimpleUploadedFile(name, content or self.clip_bytes, 'video/mp4'),
            })

    # --- FFmpeg ---

    def test_probe_and_renditions(self):
        info = probe(self.clip)
        self.assertEqual((info.width, info.height), (1280, 720))
        self.assertAlmostEqual(info.duration, 3, delta=0.2)
        self.assertTrue(info.has_audio)
        self.assertEqual([r.height for r in pick_renditions(720)], [360, 720])
        self.assertEqual([r.height for r in pick_renditions(2160)], [360, 720, 1080])
        self.assertEqual([r.height for r in pick_renditions(241)], [240])

    # --- Обычная загрузка формой ---

    def test_upload_and_process(self):
        resp = self.upload_simple()
        self.assertRedirects(resp, reverse('studio'))
        video = Video.objects.get(title='Тестовая лекция')
        self.assertEqual(video.status, Video.Status.READY, video.processing_error)
        self.assertEqual(video.duration_seconds, 3)
        self.assertEqual(video.moderation_status, Video.Moderation.PENDING)
        self.assertTrue(video.is_published)
        self.assertEqual(sorted(video.tags.values_list('name', flat=True)), ['sql', 'лекция'])

        media = Path(settings.MEDIA_ROOT)
        master = (media / video.hls_path).read_text(encoding='utf-8')
        self.assertIn('RESOLUTION=640x360', master)
        self.assertIn('RESOLUTION=1280x720', master)
        self.assertNotIn('1080p', master)
        self.assertTrue(list((media / video.hls_path).parent.glob('720p/seg_*.ts')))
        self.assertTrue((media / video.thumbnail.name).exists())

        job = video.jobs.get(kind=ProcessingJob.Kind.TRANSCODE)
        self.assertEqual(job.status, ProcessingJob.Status.DONE)
        self.assertEqual(job.metrics['percent'], 100)
        self.assertEqual(job.metrics['source']['height'], 720)

        # после транскодирования автоматически распознаётся речь (в тестах — заглушка)
        asr_job = video.jobs.get(kind=ProcessingJob.Kind.ASR)
        self.assertEqual(asr_job.status, ProcessingJob.Status.DONE, asr_job.error)
        sub = video.subtitles.get()
        self.assertEqual((sub.language, sub.source, sub.model_version), ('ru', 'asr', 'stub'))
        self.assertEqual(sub.transcript, 'Фраза номер 1.')
        self.assertEqual(asr_job.metrics['segments'], 1)

        # не видно студентам до одобрения модератором
        self.assertNotIn(video, Video.objects.published())
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(video.get_absolute_url()).status_code, 404)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(video.get_absolute_url()), 'Предпросмотр')

        Video.objects.filter(pk=video.pk).update(moderation_status=Video.Moderation.APPROVED)
        self.assertIn(video, Video.objects.published())

    def test_broken_file_marks_error_and_retry(self):
        self.upload_simple(content=b'this is not a video at all')
        video = Video.objects.get()
        self.assertEqual(video.status, Video.Status.ERROR)
        self.assertIn('не является видео', video.processing_error)
        self.assertContains(self.client.get(reverse('studio')), 'Повторить')
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('studio_retry', args=[video.uid]))
        self.assertEqual(video.jobs.count(), 2)

    def test_validation(self):
        resp = self.upload_simple(name='virus.exe')
        self.assertContains(resp, 'не поддерживается')
        self.client.force_login(self.teacher)
        resp = self.client.post(reverse('video_upload'), self.meta())
        self.assertContains(resp, 'Выберите видеофайл')
        resp = self.client.post(reverse('video_upload'), {**self.meta(), 'lesson': Lesson.objects.exclude(
            course__teacher=self.teacher).first().pk, 'file': SimpleUploadedFile('a.mp4', b'x')})
        self.assertContains(resp, 'Выберите корректный вариант')  # чужой урок
        self.assertFalse(Video.objects.exists())

    # --- Загрузка по частям с докачкой ---

    def test_chunked_upload_with_resume(self):
        self.client.force_login(self.teacher)
        data, cs = self.clip_bytes, settings.UPLOAD_CHUNK_SIZE
        init = {'filename': 'big lecture.MKV', 'size': len(data), 'fingerprint': 'big|1'}
        s = self.client.post(reverse('upload_init'), init).json()
        url = reverse('upload_chunk', args=[s['upload_id']])

        def send(offset, end):
            return self.client.post(url, {'offset': offset, 'chunk': SimpleUploadedFile('c', data[offset:end])})

        self.assertEqual(send(0, cs).json()['received'], cs)
        # повтор того же фрагмента после «обрыва» — сервер отвечает 409 и говорит, откуда продолжать
        r = send(0, cs)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()['received'], cs)
        # перезагрузка страницы: тот же файл — та же сессия, продолжаем с received
        again = self.client.post(reverse('upload_init'), init).json()
        self.assertEqual(again['upload_id'], s['upload_id'])
        self.assertEqual(again['received'], cs)
        offset = cs
        while offset < len(data):
            offset = send(offset, min(offset + cs, len(data))).json()['received']
        self.assertEqual(offset, len(data))

        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(reverse('video_upload'), {**self.meta(), 'upload_id': s['upload_id']})
        self.assertRedirects(resp, reverse('studio'))
        video = Video.objects.get()
        self.assertTrue(video.file.name.endswith('.mkv'))
        self.assertEqual(video.status, Video.Status.READY, video.processing_error)
        self.assertFalse(UploadSession.objects.exists())
        self.assertFalse((Path(settings.UPLOAD_TMP_DIR) / f"{s['upload_id']}.part").exists())

    def test_chunked_rejections(self):
        self.client.force_login(self.teacher)
        r = self.client.post(reverse('upload_init'), {'filename': 'a.exe', 'size': 10})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(reverse('upload_init'), {'filename': 'a.mp4', 'size': 11 * 1024 ** 3})
        self.assertEqual(r.status_code, 400)
        s = self.client.post(reverse('upload_init'), {'filename': 'a.mp4', 'size': 100}).json()
        # незавершённую загрузку нельзя сохранить
        resp = self.client.post(reverse('video_upload'), {**self.meta(), 'upload_id': s['upload_id']})
        self.assertContains(resp, 'не завершена')
        # чужую сессию не продолжить
        self.client.force_login(self.other_teacher)
        r = self.client.post(reverse('upload_chunk', args=[s['upload_id']]),
                             {'offset': 0, 'chunk': SimpleUploadedFile('c', b'x' * 10)})
        self.assertEqual(r.status_code, 404)

    # --- Студия: права, редактирование, удаление ---

    def test_studio_access_and_ownership(self):
        self.upload_simple()
        video = Video.objects.get()
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse('studio')).status_code, 403)
        self.assertEqual(self.client.post(reverse('upload_init'), {}).status_code, 403)
        self.client.force_login(self.other_teacher)
        self.assertNotContains(self.client.get(reverse('studio')), 'Тестовая лекция')
        self.assertEqual(self.client.get(reverse('studio_edit', args=[video.uid])).status_code, 404)
        self.assertEqual(self.client.post(reverse('studio_delete', args=[video.uid])).status_code, 404)

    def test_edit_status_publish_delete(self):
        self.upload_simple()
        video = Video.objects.get()
        resp = self.client.post(reverse('studio_edit', args=[video.uid]),
                                self.meta(title='Новое название', tags_text='экзамен', publish=''))
        self.assertRedirects(resp, reverse('studio'))
        video.refresh_from_db()
        self.assertEqual(video.title, 'Новое название')
        self.assertFalse(video.is_published)
        # ручной режим требует видео переводчика
        resp = self.client.post(reverse('studio_edit', args=[video.uid]), self.meta(ai_mode='manual'))
        self.assertContains(resp, 'загрузите видео с сурдопереводчиком')

        status = self.client.get(reverse('studio_status'), {'uid': str(video.uid)}).json()
        self.assertEqual(status['videos'][0]['status'], 'ready')
        self.assertEqual(status['videos'][0]['percent'], 100)

        self.client.post(reverse('studio_publish', args=[video.uid]))
        video.refresh_from_db()
        self.assertTrue(video.is_published)

        media = Path(settings.MEDIA_ROOT)
        hls_dir = (media / video.hls_path).parent
        files = [media / video.file.name, media / video.thumbnail.name, hls_dir]
        self.client.post(reverse('studio_delete', args=[video.uid]))
        self.assertFalse(Video.objects.exists())
        self.assertFalse(any(p.exists() for p in files))

    # --- Отдельный обработчик очереди ---

    @override_settings(VIDEO_PROCESSING_MODE='worker')
    def test_worker_command(self):
        self.upload_simple()
        video = Video.objects.get()
        self.assertEqual(video.status, Video.Status.UPLOADED)  # в режиме worker ждёт обработчика
        out = StringIO()
        call_command('process_videos', '--once', stdout=out)
        video.refresh_from_db()
        self.assertEqual(video.status, Video.Status.READY)
        self.assertIn('Готово', out.getvalue())
        # следующий шаг (распознавание) встал в очередь и выполнен тем же обработчиком
        self.assertEqual(video.jobs.get(kind=ProcessingJob.Kind.ASR).status, ProcessingJob.Status.DONE)
        self.assertTrue(video.subtitles.exists())
