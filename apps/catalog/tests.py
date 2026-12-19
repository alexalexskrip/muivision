from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.ai.models import SignTrack, Subtitle
from apps.catalog.models import Category, Course, Lesson
from apps.catalog.templatetags.ui import ago, plural_ru, views_ru
from apps.videos.models import Progress, Subscription, Video


def make_video(title, author, lesson=None, category=None, published=True, views=0, days=1, **kw):
    return Video.objects.create(
        title=title, uploaded_by=author, lesson=lesson, category=category,
        file='videos/original/x.mp4',
        status=Video.Status.READY if published else Video.Status.PROCESSING,
        moderation_status=Video.Moderation.APPROVED,
        is_published=published, views_count=views,
        published_at=timezone.now() - timedelta(days=days), duration_seconds=600, **kw,
    )


class FiltersTest(TestCase):
    def test_plural(self):
        self.assertEqual([plural_ru(n, 'видео', 'видео', 'видео') for n in (1, 2, 5)], ['видео'] * 3)
        self.assertEqual([plural_ru(n, 'день', 'дня', 'дней') for n in (1, 3, 11, 21, 25, 112)],
                         ['день', 'дня', 'дней', 'день', 'дней', 'дней'])

    def test_views(self):
        self.assertEqual(views_ru(1), '1 просмотр')
        self.assertEqual(views_ru(3), '3 просмотра')
        self.assertEqual(views_ru(1500), '1,5 тыс. просмотров')
        self.assertEqual(views_ru(48213), '48 тыс. просмотров')
        self.assertEqual(views_ru(1_250_000), '1,2 млн просмотров')

    def test_ago(self):
        now = timezone.now()
        self.assertEqual(ago(now - timedelta(days=3, hours=7)), '3 дня назад')
        self.assertEqual(ago(now - timedelta(minutes=5)), '5 минут назад')
        self.assertEqual(ago(now - timedelta(days=45)), '1 месяц назад')


class PagesTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.student = User.objects.get(email='student1@muiv.ru')
        cls.it = Category.objects.get(slug='it')
        cls.course = Course.objects.get(title='Базы данных')
        cls.lesson = cls.course.lessons.first()
        cls.v_course = make_video('SQL для начинающих', cls.teacher, lesson=cls.lesson, views=500)
        cls.v_event = make_video('День открытых дверей', cls.teacher, category=cls.it, views=50, days=0)
        cls.v_hidden = make_video('Черновик лекции', cls.teacher, lesson=cls.lesson, published=False)
        cls.v_rejected = make_video('Отклонённое видео', cls.teacher, lesson=cls.lesson)
        Video.objects.filter(pk=cls.v_rejected.pk).update(moderation_status=Video.Moderation.REJECTED)
        SignTrack.objects.create(video=cls.v_course, status=SignTrack.Status.READY)
        Subtitle.objects.create(video=cls.v_event, transcript='Рассказываем про приёмную комиссию')

    def test_home_shows_only_published(self):
        resp = self.client.get(reverse('home'))
        self.assertContains(resp, 'SQL для начинающих')
        self.assertContains(resp, 'День открытых дверей')
        self.assertNotContains(resp, 'Черновик лекции')
        self.assertNotContains(resp, 'Отклонённое видео')
        self.assertContains(resp, 'РЖЯ')  # значок сурдоперевода
        self.assertContains(resp, 'Экономика')  # категории в боковом меню

    def test_home_empty_state(self):
        Video.objects.all().delete()
        self.assertContains(self.client.get(reverse('home')), 'Видео пока нет')

    def test_category_includes_course_categories(self):
        resp = self.client.get(reverse('category', args=['it']))
        self.assertContains(resp, 'SQL для начинающих')  # через курс «Базы данных» (IT)
        self.assertContains(resp, 'День открытых дверей')  # напрямую
        self.assertNotContains(self.client.get(reverse('category', args=['law'])), 'SQL для начинающих')
        self.assertEqual(self.client.get(reverse('category', args=['nope'])).status_code, 404)

    def test_search(self):
        self.assertContains(self.client.get(reverse('search'), {'q': 'sql'}), 'SQL для начинающих')
        self.assertContains(self.client.get(reverse('search'), {'q': 'Петров'}), 'SQL для начинающих')
        self.assertContains(self.client.get(reverse('search'), {'q': 'приёмную'}), 'День открытых дверей')
        resp = self.client.get(reverse('search'), {'q': 'черновик'})
        self.assertContains(resp, 'ничего не найдено')

    def test_sort_popular(self):
        resp = self.client.get(reverse('category', args=['it']), {'sort': 'popular'})
        titles = [v.title for v in resp.context['videos']]
        self.assertEqual(titles, ['SQL для начинающих', 'День открытых дверей'])

    def test_video_detail_counts_views(self):
        url = self.v_course.get_absolute_url()
        self.client.get(url)
        self.client.get(url)
        self.v_course.refresh_from_db()
        self.assertEqual(self.v_course.views_count, 502)
        self.assertEqual(self.client.get(self.v_hidden.get_absolute_url()).status_code, 404)

    def test_course_and_subscription(self):
        url = reverse('course_detail', args=[self.course.pk])
        self.assertContains(self.client.get(url), 'Войдите, чтобы подписаться')
        self.client.force_login(self.student)
        self.client.post(reverse('course_subscribe', args=[self.course.pk]))
        self.assertTrue(Subscription.objects.filter(user=self.student, course=self.course).exists())
        self.assertContains(self.client.get(url), 'Вы подписаны')
        self.assertContains(self.client.get(reverse('subscriptions')), 'SQL для начинающих')
        self.client.post(reverse('course_subscribe', args=[self.course.pk]))
        self.assertFalse(Subscription.objects.exists())

    def test_recommendations_skip_watched(self):
        self.client.force_login(self.student)
        Subscription.objects.create(user=self.student, course=self.course)
        resp = self.client.get(reverse('home'))
        self.assertEqual(resp.context['recommended'][0], self.v_course)
        Progress.objects.create(user=self.student, video=self.v_course, status=Progress.Status.WATCHED)
        resp = self.client.get(reverse('home'))
        self.assertNotIn(self.v_course, resp.context['recommended'])

    def test_home_blocks_do_not_repeat(self):
        resp = self.client.get(reverse('home'))
        ids = [v.pk for key in ('recommended', 'popular', 'lectures') for v in resp.context[key]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_personal_pages_require_login(self):
        for name in ('history', 'subscriptions', 'playlists'):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_history(self):
        self.client.force_login(self.student)
        Progress.objects.create(user=self.student, video=self.v_course, current_position_seconds=300)
        resp = self.client.get(reverse('history'))
        self.assertContains(resp, 'SQL для начинающих')
        self.assertContains(resp, 'width: 50%')

    def test_upload_only_for_teachers(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse('video_upload')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('home')), 'Загрузить')
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('video_upload')).status_code, 200)
        self.assertContains(self.client.get(reverse('home')), 'Загрузить')
