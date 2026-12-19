"""учёт просмотров, метрики, панели аналитики, экспорт CSV."""

from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Lesson
from apps.videos.models import Progress, ProcessingJob, Video

from . import metrics
from .models import VideoView

User = get_user_model()


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.other_teacher = User.objects.get(email='kuznetsova@muiv.ru')
        cls.admin = User.objects.get(email='admin@muiv.ru')
        cls.moderator = User.objects.filter(role='moderator').first()
        cls.student = User.objects.filter(role='student').first()
        lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()
        cls.video = Video.objects.create(title='Лекция А', uploaded_by=cls.teacher, lesson=lesson,
                                         file='videos/original/a.mp4', duration_seconds=100,
                                         status=Video.Status.READY, is_published=True,
                                         moderation_status=Video.Moderation.APPROVED)
        cls.foreign = Video.objects.create(title='Чужая лекция', uploaded_by=cls.other_teacher,
                                           file='videos/original/b.mp4', duration_seconds=50,
                                           status=Video.Status.READY, is_published=True,
                                           moderation_status=Video.Moderation.APPROVED)

    def view(self, video, days_ago=0, far=0, watched=None, **kw):
        return VideoView.objects.create(video=video, date=timezone.localdate() - timedelta(days=days_ago),
                                        max_position=far, watched_seconds=far if watched is None else watched, **kw)


class TrackingTest(Base):
    def heartbeat(self, token, **data):
        return self.client.post(reverse('analytics_heartbeat'), {'token': token, **data})

    def test_guest_view_is_recorded_and_updated(self):
        resp = self.client.get(reverse('video_detail', args=[self.video.uid]))
        token = resp.context['view_token']
        self.assertContains(resp, 'data-view-token')
        view = VideoView.objects.get(video=self.video)
        self.assertIsNone(view.user)
        self.assertEqual(self.heartbeat(token, watched=15, position=15, captions='1').status_code, 204)
        self.heartbeat(token, watched=10, position=12, sign='1')
        view.refresh_from_db()
        self.assertEqual((view.watched_seconds, view.max_position, view.sign_on, view.captions_on), (25, 15, True, True))

    def test_limits_and_bad_token(self):
        self.client.force_login(self.student)
        token = self.client.get(reverse('video_detail', args=[self.video.uid])).context['view_token']
        self.heartbeat(token, watched=9999, position=9999)
        view = VideoView.objects.get(video=self.video)
        self.assertEqual(view.user, self.student)
        self.assertEqual(view.watched_seconds, 120)      # не больше 2 минут за одну отправку
        self.assertEqual(view.max_position, 100)          # не дальше конца видео
        for _ in range(5):
            self.heartbeat(token, watched=120, position=100)
        view.refresh_from_db()
        self.assertEqual(view.watched_seconds, 300)       # не больше трёх длительностей
        self.assertEqual(self.heartbeat('подделка', watched=10).status_code, 400)

    def test_preview_is_not_counted(self):
        Video.objects.filter(pk=self.video.pk).update(moderation_status=Video.Moderation.PENDING)
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('video_detail', args=[self.video.uid]))
        self.assertEqual(resp.context['view_token'], '')
        self.assertFalse(VideoView.objects.exists())


class MetricsTest(Base):
    def test_overview_daily_and_retention(self):
        self.view(self.video, far=100, watched=100, user=self.student, sign_on=True)
        self.view(self.video, far=50, watched=60, captions_on=True)
        self.view(self.video, far=10, watched=10)
        self.view(self.video, days_ago=1, far=0, watched=0)
        self.view(self.video, days_ago=40, far=100)                 # вне периода
        period = metrics.Period.last(7)
        videos = Video.objects.filter(pk=self.video.pk)
        o = metrics.overview(videos, period)
        self.assertEqual(o['views'], 4)
        self.assertEqual(o['viewers'], 1)
        self.assertEqual(o['guest_views'], 3)
        self.assertEqual(o['completion'], round(100 * (1 + 0.5 + 0.1) / 3))   # просмотры без времени не считаются
        self.assertEqual(o['engaged'], 50)                                     # ≥ 30 с — 2 из 4
        self.assertEqual(o['sign_share'], 25)
        self.assertEqual(o['captions_share'], 25)

        days = metrics.daily(videos, period)
        self.assertEqual(len(days), 7)
        self.assertEqual(days[-1]['views'], 3)
        self.assertEqual(days[-2]['views'], 1)
        self.assertEqual(sum(d['views'] for d in days), 4)

        curve = {p['pct']: p['share'] for p in metrics.retention(self.video, period)}
        self.assertEqual(curve[0], 100)
        self.assertEqual(curve[50], 67)     # 2 из 3 дошли до середины
        self.assertEqual(curve[100], 33)

    def test_report_queries(self):
        Progress.objects.create(user=self.student, video=self.video, status=Progress.Status.WATCHED,
                                current_position_seconds=100)
        top = metrics.top_lessons(Video.objects.all())
        self.assertEqual(top[0]['title'], self.video.lesson.title)
        completion = metrics.completion_by_video(Video.objects.filter(pk=self.video.pk))
        self.assertEqual(completion[0]['completion'], 100.0)
        inst = {r['name']: r for r in metrics.institutes_stats()}
        self.assertTrue(any(r['course_count'] for r in inst.values()))
        self.assertTrue(all(r['lesson_count'] >= 0 for r in metrics.active_courses()))

    def test_ai_load(self):
        now = timezone.now()
        ProcessingJob.objects.create(video=self.video, kind=ProcessingJob.Kind.ASR, status=ProcessingJob.Status.DONE,
                                     started_at=now, finished_at=now,
                                     metrics={'seconds': 30, 'audio_seconds': 60, 'realtime_factor': 2.0})
        ProcessingJob.objects.create(video=self.video, kind=ProcessingJob.Kind.ASR, status=ProcessingJob.Status.FAILED)
        load = metrics.ai_load(Video.objects.all(), metrics.Period.last(7))
        asr = next(r for r in load['rows'] if r['kind'] == 'asr')
        self.assertEqual((asr['total'], asr['failed'], asr['avg_seconds'], asr['realtime_factor']), (2, 1, 30, 2.0))
        self.assertEqual(load['daily'][-1]['minutes'], 0.5)


class DashboardTest(Base):
    def test_admin_dashboard_access(self):
        url = reverse('analytics')
        for user in (self.student, self.teacher, self.moderator):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        self.view(self.video, far=50)
        resp = self.client.get(url, {'days': 7})
        self.assertContains(resp, 'Просмотры по дням')
        self.assertContains(resp, 'class="chart"')
        self.assertContains(resp, 'Нагрузка на ИИ-модуль')
        self.assertContains(resp, 'Институты: пользователи и курсы')
        self.assertNotContains(resp, 'Демонстрационные данные')

    def test_teacher_sees_only_own_videos(self):
        self.view(self.video, far=50)
        self.view(self.foreign, far=50)
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('studio_analytics'))
        self.assertEqual(resp.context['overview']['views'], 1)
        self.assertContains(resp, 'Лекция А')
        self.assertNotContains(resp, 'Чужая лекция')
        resp = self.client.get(reverse('studio_video_analytics', args=[self.video.uid]))
        self.assertContains(resp, 'Удержание зрителей')
        self.assertEqual(self.client.get(reverse('studio_video_analytics', args=[self.foreign.uid])).status_code, 404)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse('studio_analytics')).status_code, 403)

    def test_csv_export(self):
        self.view(self.video, far=50)
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('analytics_export', args=['videos']), {'scope': 'own'})
        body = resp.content.decode('utf-8')
        self.assertTrue(body.startswith('﻿'))
        self.assertIn('attachment;', resp['Content-Disposition'])
        self.assertIn('Лекция А;', body)
        self.assertNotIn('Чужая лекция', body)
        for report in ('daily', 'completion', 'top_lessons', 'progress'):
            self.assertEqual(self.client.get(reverse('analytics_export', args=[report])).status_code, 200, report)
        # отчёты руководства — только администратору
        self.assertEqual(self.client.get(reverse('analytics_export', args=['institutes'])).status_code, 404)
        self.client.force_login(self.admin)
        for report in ('institutes', 'courses', 'ai_load'):
            self.assertEqual(self.client.get(reverse('analytics_export', args=[report])).status_code, 200, report)
        self.assertEqual(self.client.get(reverse('analytics_export', args=['nope'])).status_code, 404)

    def test_seed_analytics_is_marked_as_demo(self):
        call_command('seed_analytics', days=10, per_day=5, stdout=StringIO())
        self.assertTrue(VideoView.objects.filter(is_synthetic=True).exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('analytics')), 'Демонстрационные данные')
        call_command('seed_analytics', clear=True, stdout=StringIO())
        self.assertFalse(VideoView.objects.filter(is_synthetic=True).exists())
