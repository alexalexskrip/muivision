"""страница просмотра, субтитры WebVTT, сохранение позиции, закладки."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.ai.models import Subtitle
from apps.ai.vtt import segments_to_vtt, timestamp
from apps.catalog.models import Lesson
from apps.videos.models import Bookmark, Progress, Video

User = get_user_model()


class VttTest(TestCase):
    def test_timestamp(self):
        self.assertEqual(timestamp(0), '00:00:00.000')
        self.assertEqual(timestamp(3725.5), '01:02:05.500')
        self.assertEqual(timestamp(-1), '00:00:00.000')

    def test_segments(self):
        vtt = segments_to_vtt([
            {'start': 1, 'end': 3.25, 'text': '  Привет,   студенты '},
            {'start': 5, 'end': 4, 'text': 'конец раньше начала'},
            {'start': 6, 'end': 7, 'text': ''},
            {'start': 'x', 'end': 9, 'text': 'битый'},
            {'start': 8, 'end': 9, 'text': 'a --> b', 'speaker': 'Петров'},
        ])
        self.assertTrue(vtt.startswith('WEBVTT\n'))
        self.assertIn('1\n00:00:01.000 --> 00:00:03.250\nПривет, студенты\n', vtt)
        self.assertIn('2\n00:00:08.000 --> 00:00:09.000\n<v Петров>a → b\n', vtt)
        self.assertNotIn('битый', vtt)
        self.assertNotIn('конец', vtt)


class PlayerTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.student = User.objects.get(email='student1@muiv.ru')
        cls.other = User.objects.get(email='student2@muiv.ru')
        lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()
        common = dict(uploaded_by=cls.teacher, lesson=lesson, file='videos/original/x.mp4',
                      duration_seconds=600, status=Video.Status.READY)
        cls.video = Video.objects.create(
            title='Опубликованное', hls_path='videos/hls/x/master.m3u8', is_published=True,
            moderation_status=Video.Moderation.APPROVED, published_at=timezone.now(), **common)
        cls.draft = Video.objects.create(title='Черновик', **common)
        Subtitle.objects.create(video=cls.video, transcript='Добрый день',
                                segments=[{'start': 0.5, 'end': 2, 'text': 'Добрый день'}])

    def url(self, name, video=None, **kw):
        return reverse(name, kwargs={'uid': (video or self.video).uid, **kw})

    # --- страница просмотра ---
    def test_page_has_player_hls_and_track(self):
        resp = self.client.get(self.url('video_detail'))
        self.assertContains(resp, 'data-player')
        self.assertContains(resp, 'data-hls="/media/videos/hls/x/master.m3u8"')
        self.assertContains(resp, 'kind="subtitles" srclang="ru"')
        self.assertContains(resp, 'vendor/hls.js/hls.min.js')
        self.assertNotContains(resp, 'data-bookmark-form')  # гостю закладки не показываем

    def test_draft_hidden_from_students_visible_to_author(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.url('video_detail', self.draft)).status_code, 404)
        self.assertEqual(self.client.get(self.url('video_subtitles', self.draft, lang='ru')).status_code, 404)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(self.url('video_detail', self.draft)), 'Предпросмотр')

    def test_resume_position(self):
        self.client.force_login(self.student)
        Progress.objects.create(user=self.student, video=self.video, current_position_seconds=125)
        self.assertContains(self.client.get(self.url('video_detail')), 'data-resume="125"')
        Progress.objects.filter(user=self.student).update(current_position_seconds=595)  # почти досмотрено
        self.assertContains(self.client.get(self.url('video_detail')), 'data-resume="0"')

    # --- субтитры ---
    def test_subtitles_vtt(self):
        resp = self.client.get(self.url('video_subtitles', lang='ru'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'text/vtt; charset=utf-8')
        self.assertIn('00:00:00.500 --> 00:00:02.000\nДобрый день', resp.content.decode())
        self.assertEqual(self.client.get(self.url('video_subtitles', lang='en')).status_code, 404)

    # --- прогресс ---
    def test_progress_saved_and_watched(self):
        self.client.force_login(self.student)
        resp = self.client.post(self.url('video_progress'), {'position': '42.7'})
        self.assertEqual(resp.json(), {'position': 42, 'status': 'in_progress'})
        resp = self.client.post(self.url('video_progress'), {'position': 550})
        self.assertEqual(resp.json()['status'], 'watched')
        p = Progress.objects.get(user=self.student, video=self.video)
        self.assertEqual(p.current_position_seconds, 550)
        # история просмотров
        self.assertContains(self.client.get(reverse('history')), 'Опубликованное')

    def test_progress_validation_and_guest(self):
        self.assertEqual(self.client.post(self.url('video_progress'), {'position': 5}).status_code, 204)
        self.assertFalse(Progress.objects.exists())
        self.client.force_login(self.student)
        for bad in ('', 'abc', '-3', '10000'):
            self.assertEqual(self.client.post(self.url('video_progress'), {'position': bad}).status_code, 400, bad)
        self.assertEqual(self.client.get(self.url('video_progress')).status_code, 405)

    def test_progress_requires_csrf(self):
        from django.test import Client
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.student)
        self.assertEqual(client.post(self.url('video_progress'), {'position': 5}).status_code, 403)

    # --- закладки ---
    def test_bookmarks(self):
        self.client.force_login(self.student)
        resp = self.client.post(self.url('bookmark_add'), {'position': 90, 'note': '  важная   формула '})
        self.assertEqual(resp.status_code, 201)
        bm = Bookmark.objects.get(pk=resp.json()['id'])
        self.assertEqual((bm.position_seconds, bm.note), (90, 'важная формула'))
        page = self.client.get(self.url('video_detail'))
        self.assertContains(page, 'data-seek-to="90">1:30</button>')
        self.assertEqual(self.client.post(self.url('bookmark_add'), {'position': 601}).status_code, 400)
        # чужую закладку удалить нельзя
        self.client.force_login(self.other)
        delete_url = reverse('bookmark_delete', kwargs={'pk': bm.pk})
        self.assertEqual(self.client.post(delete_url).status_code, 404)
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(delete_url).status_code, 204)
        self.assertFalse(Bookmark.objects.exists())

    def test_bookmarks_require_login(self):
        resp = self.client.post(self.url('bookmark_add'), {'position': 5})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Bookmark.objects.exists())
