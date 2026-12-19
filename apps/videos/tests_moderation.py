"""модерация, уведомления, курсы и уроки в кабинете, видео переводчика."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import AuditLog, Notification
from apps.ai.models import SignTrack, Subtitle
from apps.catalog.models import Course, Institute, Lesson

from .models import ModerationReview, Video

User = get_user_model()


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.other_teacher = User.objects.get(email='kuznetsova@muiv.ru')
        cls.moderator = User.objects.filter(role='moderator').first()
        cls.student = User.objects.filter(role='student').first()
        cls.lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()

    def make_video(self, **kw):
        defaults = dict(title='Новая лекция', uploaded_by=self.teacher, lesson=self.lesson,
                        file='videos/original/x.mp4', duration_seconds=20, status=Video.Status.READY,
                        is_published=True, moderation_status=Video.Moderation.PENDING)
        defaults.update(kw)
        return Video.objects.create(**defaults)


class ModerationTest(Base):
    def setUp(self):
        self.video = self.make_video()
        Subtitle.objects.create(video=self.video, language='ru', segments=[
            {'start': 0, 'end': 3, 'text': 'Здравствуйте.', 'confidence': 0.4}])
        self.track = SignTrack.objects.create(video=self.video, status=SignTrack.Status.REVIEW,
                                              glosses=[{'start': 0, 'end': 1, 'gloss': 'ЗДРАВСТВУЙТЕ', 'kind': 'sign'}])

    def decide(self, decision, comment='', approve_sign=False, **extra):
        data = {'decision': decision, 'comment': comment, **extra}
        if approve_sign:
            data['approve_sign'] = 'on'
        return self.client.post(reverse('moderation_review', args=[self.video.uid]), data)

    def test_access_only_for_moderators(self):
        url = reverse('moderation')
        self.assertEqual(self.client.get(url).status_code, 302)
        for user in (self.student, self.teacher):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.get(reverse('moderation_review', args=[self.video.uid])).status_code, 403)
        self.client.force_login(self.moderator)
        resp = self.client.get(url)
        self.assertContains(resp, self.video.title)
        self.assertContains(resp, 'глоссы ждут проверки')

    def test_queue_shows_only_processed_pending(self):
        processing = self.make_video(title='Ещё обрабатывается', status=Video.Status.PROCESSING)
        approved = self.make_video(title='Уже одобрено', moderation_status=Video.Moderation.APPROVED)
        self.client.force_login(self.moderator)
        resp = self.client.get(reverse('moderation'))
        titles = [v.title for v in resp.context['page_obj'].object_list]
        self.assertIn(self.video.title, titles)
        self.assertNotIn(processing.title, titles)
        self.assertNotIn(approved.title, titles)
        self.assertContains(resp, 'обрабатывается')
        # счётчик в меню
        self.assertGreaterEqual(resp.context['moderation_counts']['videos'], 1)

    def test_review_page_shows_quality_hints(self):
        self.client.force_login(self.moderator)
        resp = self.client.get(reverse('moderation_review', args=[self.video.uid]))
        self.assertContains(resp, '1 реплик с низкой уверенностью')
        self.assertContains(resp, 'data-player')
        self.assertContains(resp, 'data-sign-window')   # дорожка на проверке видна модератору
        self.assertContains(resp, 'Утвердить и дорожку сурдоперевода')

    def test_approve_publishes_and_notifies_author(self):
        self.client.force_login(self.moderator)
        resp = self.decide('approved', approve_sign=True)
        self.assertRedirects(resp, reverse('moderation'))
        self.video.refresh_from_db()
        self.track.refresh_from_db()
        self.assertEqual(self.video.moderation_status, Video.Moderation.APPROVED)
        self.assertIsNotNone(self.video.published_at)
        self.assertEqual(self.track.status, SignTrack.Status.READY)
        review = ModerationReview.objects.get(video=self.video)
        self.assertTrue(review.sign_approved)
        note = Notification.objects.get(user=self.teacher, kind='moderation')
        self.assertIn('одобрено', note.text)
        self.assertIn('сурдопереводом', note.text)
        self.assertTrue(AuditLog.objects.filter(action='moderation_approved', user=self.moderator).exists())
        self.assertTrue(Video.objects.published().filter(pk=self.video.pk).exists())

    def test_approve_without_sign_keeps_track_on_review(self):
        self.client.force_login(self.moderator)
        self.decide('approved')
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, SignTrack.Status.REVIEW)
        # затем — отдельное утверждение сурдоперевода из вкладки «Сурдоперевод»
        resp = self.client.get(reverse('moderation'), {'tab': 'signs'})
        self.assertContains(resp, self.video.title)
        self.client.post(reverse('moderation_approve_sign', args=[self.video.uid]))
        self.track.refresh_from_db()
        self.assertEqual(self.track.status, SignTrack.Status.READY)

    def test_needs_fix_requires_comment_then_resubmit(self):
        self.client.force_login(self.moderator)
        resp = self.decide('needs_fix')
        self.assertContains(resp, 'Напишите автору')
        self.decide('needs_fix', comment='На 0:12 неверный термин в субтитрах.')
        self.video.refresh_from_db()
        self.assertEqual(self.video.moderation_status, Video.Moderation.NEEDS_FIX)
        self.assertFalse(Video.objects.published().filter(pk=self.video.pk).exists())
        note = Notification.objects.get(user=self.teacher)
        self.assertIn('0:12', note.text)

        # автор видит замечание и отправляет повторно
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('studio_edit', args=[self.video.uid]))
        self.assertContains(resp, 'Модератор просит исправить')
        self.assertContains(resp, 'неверный термин')
        self.client.post(reverse('studio_resubmit', args=[self.video.uid]), {'note': 'Исправил термин'})
        self.video.refresh_from_db()
        self.assertEqual(self.video.moderation_status, Video.Moderation.PENDING)
        self.assertTrue(Notification.objects.filter(user=self.moderator, kind='resubmit',
                                                    text__contains='Исправил термин').exists())
        # повторная отправка одобренного видео не меняет статус
        Video.objects.filter(pk=self.video.pk).update(moderation_status=Video.Moderation.APPROVED)
        self.client.post(reverse('studio_resubmit', args=[self.video.uid]))
        self.video.refresh_from_db()
        self.assertEqual(self.video.moderation_status, Video.Moderation.APPROVED)

    def test_reject_and_history(self):
        self.client.force_login(self.moderator)
        self.decide('rejected', comment='Не учебный материал.')
        self.video.refresh_from_db()
        self.assertEqual(self.video.moderation_status, Video.Moderation.REJECTED)
        resp = self.client.get(reverse('moderation'), {'tab': 'history'})
        self.assertContains(resp, 'Не учебный материал.')
        resp = self.client.get(reverse('moderation'), {'tab': 'rejected'})
        self.assertContains(resp, self.video.title)

    def test_next_goes_to_following_video(self):
        later = self.make_video(title='Следующая')
        self.client.force_login(self.moderator)
        resp = self.decide('approved', next='1')
        self.assertRedirects(resp, reverse('moderation_review', args=[later.uid]))

    def test_cannot_approve_unprocessed(self):
        Video.objects.filter(pk=self.video.pk).update(status=Video.Status.PROCESSING)
        self.client.force_login(self.moderator)
        self.decide('approved')
        self.video.refresh_from_db()
        self.assertEqual(self.video.moderation_status, Video.Moderation.PENDING)

    def test_moderator_can_edit_subtitles_and_glosses_of_any_video(self):
        self.client.force_login(self.moderator)
        for name in ('studio_subtitles', 'studio_sign'):
            resp = self.client.get(reverse(name, args=[self.video.uid]))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'К проверке')
        # чужой преподаватель — нет
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(reverse('studio_sign', args=[self.video.uid])).status_code, 404)


class NotificationTest(Base):
    def test_bell_list_and_go(self):
        Notification.send(self.student, 'Проверка', '/history/')
        Notification.send(self.student, 'Проверка', '/history/')          # дубль не создаётся
        Notification.send(self.student, 'Внешняя', 'https://evil.example/')
        self.assertEqual(Notification.objects.filter(user=self.student).count(), 2)
        self.client.force_login(self.student)
        resp = self.client.get(reverse('home'))
        self.assertContains(resp, 'class="bell__count"')
        note = Notification.objects.get(text='Проверка')
        self.assertRedirects(self.client.get(reverse('notification_go', args=[note.pk])), '/history/',
                             fetch_redirect_response=False)
        evil = Notification.objects.get(text='Внешняя')
        resp = self.client.get(reverse('notification_go', args=[evil.pk]))
        self.assertEqual(resp['Location'], reverse('notifications'))   # внешние ссылки не открываем
        self.client.get(reverse('notifications'))
        self.assertFalse(Notification.objects.filter(user=self.student, is_read=False).exists())
        # чужое уведомление
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('notification_go', args=[note.pk])).status_code, 404)


class CourseCabinetTest(Base):
    def test_create_course_and_lessons(self):
        self.client.force_login(self.teacher)
        inst = Institute.objects.first()
        resp = self.client.post(reverse('studio_course_create'), {
            'title': 'Теория графов', 'description': '', 'institute': inst.pk, 'status': 'active'})
        course = Course.objects.get(title='Теория графов')
        self.assertEqual(course.teacher, self.teacher)
        self.assertRedirects(resp, reverse('studio_course', args=[course.pk]))
        for title in ('Введение', 'SQL', 'Нормализация'):
            self.client.post(reverse('studio_lesson_add', args=[course.pk]), {'lesson-title': title})
        self.assertEqual(list(course.lessons.values_list('order_num', 'title')),
                         [(1, 'Введение'), (2, 'SQL'), (3, 'Нормализация')])

        last = course.lessons.get(title='Нормализация')
        self.client.post(reverse('studio_lesson_move', args=[last.pk]), {'dir': 'up'})
        self.assertEqual(list(course.lessons.values_list('title', flat=True)), ['Введение', 'Нормализация', 'SQL'])

        first = course.lessons.get(title='Введение')
        self.client.post(reverse('studio_lesson_delete', args=[first.pk]))
        self.assertEqual(list(course.lessons.values_list('order_num', 'title')), [(1, 'Нормализация'), (2, 'SQL')])

        self.client.post(reverse('studio_lesson_edit', args=[course.lessons.get(title='SQL').pk]),
                         {'title': 'Язык SQL', 'description': 'SELECT, JOIN'})
        self.assertTrue(course.lessons.filter(title='Язык SQL', order_num=2).exists())

        resp = self.client.get(reverse('studio_courses'))
        self.assertContains(resp, 'Теория графов')
        # загрузка с подставленным уроком
        lesson = course.lessons.first()
        resp = self.client.get(reverse('video_upload'), {'lesson': lesson.pk})
        self.assertEqual(resp.context['form']['lesson'].value(), str(lesson.pk))

    def test_other_teacher_cannot_touch_course(self):
        course = Course.objects.filter(teacher=self.teacher).first()
        lesson = course.lessons.first()
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(reverse('studio_course', args=[course.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('studio_lesson_delete', args=[lesson.pk])).status_code, 404)
        self.assertTrue(Lesson.objects.filter(pk=lesson.pk).exists())
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse('studio_courses')).status_code, 403)

    def test_course_with_videos_cannot_be_deleted(self):
        self.make_video()
        course = self.lesson.course
        self.client.force_login(self.teacher)
        self.client.post(reverse('studio_course_delete', args=[course.pk]))
        self.assertTrue(Course.objects.filter(pk=course.pk).exists())


@override_settings(MEDIA_ROOT='media_test_signer')
class SignerVideoTest(Base):
    def tearDown(self):
        import shutil
        shutil.rmtree('media_test_signer', ignore_errors=True)

    def test_manual_mode_shows_interpreter_video(self):
        video = self.make_video(moderation_status=Video.Moderation.APPROVED, ai_mode=Video.AIMode.MANUAL)
        video.signer_file.save('s.mp4', SimpleUploadedFile('s.mp4', b'\x00' * 10), save=True)
        resp = self.client.get(reverse('video_detail', args=[video.uid]))
        self.assertContains(resp, 'data-sign-window')
        self.assertContains(resp, f'data-signer="{video.signer_file.url}"')
        self.assertContains(resp, 'Переводчик')
        # не в ручном режиме видео переводчика не показывается
        Video.objects.filter(pk=video.pk).update(ai_mode=Video.AIMode.AUTO)
        self.assertNotContains(self.client.get(reverse('video_detail', args=[video.uid])), 'data-sign-window')
