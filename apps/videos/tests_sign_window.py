"""окно сурдоперевода в плеере и словарь жестов."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.ai import gloss
from apps.ai.models import Gesture, SignTrack
from apps.catalog.models import Lesson

from .models import Video

User = get_user_model()


class SignWindowTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.student = User.objects.filter(role='student').first()
        lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()
        cls.video = Video.objects.create(title='Лекция', uploaded_by=cls.teacher, lesson=lesson,
                                         file='videos/original/x.mp4', duration_seconds=20,
                                         status=Video.Status.READY, is_published=True,
                                         moderation_status=Video.Moderation.APPROVED)
        glosses, _ = gloss.translate_segments(
            [{'start': 0.5, 'end': 4, 'text': 'Здравствуйте! Где хранятся данные?'},
             {'start': 5, 'end': 8, 'text': 'Сегодня изучаем SQL.'}],
            gloss.Dictionary.from_db())
        cls.track = SignTrack.objects.create(video=cls.video, glosses=glosses, status=SignTrack.Status.READY,
                                             model_version='rules-v1/test')
        cls.watch = reverse('video_detail', args=[cls.video.uid])
        cls.json = reverse('video_sign_track', args=[cls.video.uid])

    def set_status(self, status):
        SignTrack.objects.filter(pk=self.track.pk).update(status=status)

    def test_ready_track_is_shown_in_player(self):
        resp = self.client.get(self.watch)
        self.assertContains(resp, 'data-sign-window')
        self.assertContains(resp, 'data-act="sign"')
        self.assertContains(resp, 'js/avatar.js')
        self.assertContains(resp, 'Сурдоперевод (окно аватара)')   # горячая клавиша в справке

    def test_track_json_is_compact_and_synced_to_glosses(self):
        data = self.client.get(self.json).json()
        self.assertEqual(data['status'], 'ready')
        self.assertEqual(len(data['glosses']), len(self.track.glosses))
        first = data['glosses'][0]
        self.assertEqual(first[:4], [round(self.track.glosses[0]['start'], 3), round(self.track.glosses[0]['end'], 3),
                                     'ЗДРАВСТВУЙТЕ', 'sign'])
        questions = {g[2] for g in data['glosses'] if g[4]}
        self.assertEqual(questions, {'ХРАНИТЬ', 'ДАННЫЕ', 'ГДЕ'})
        self.assertIn(['SQL', 'fingerspell'], [g[2:4] for g in data['glosses']])
        starts = [g[0] for g in data['glosses']]
        self.assertEqual(starts, sorted(starts))

    def test_custom_animation_from_dictionary_is_sent(self):
        anim = {'keys': [{'t': 0, 'R': {'at': 'chin', 'shape': 'flat'}}, {'t': 1, 'R': {'at': 'neutral', 'shape': 'flat'}}]}
        Gesture.objects.filter(gloss='СЕГОДНЯ').update(animation=anim)
        data = self.client.get(self.json).json()
        self.assertEqual(data['animations'], {'СЕГОДНЯ': anim})

    def test_track_on_review_visible_only_to_author(self):
        self.set_status(SignTrack.Status.REVIEW)
        self.assertNotContains(self.client.get(self.watch), 'data-sign-window')
        self.assertEqual(self.client.get(self.json).status_code, 404)
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(self.json).status_code, 404)
        self.client.force_login(self.teacher)
        self.assertContains(self.client.get(self.watch), 'на проверке')
        self.assertEqual(self.client.get(self.json).json()['status'], 'review')

    def test_no_window_without_track(self):
        for status in (SignTrack.Status.PENDING, SignTrack.Status.ERROR):
            self.set_status(status)
            resp = self.client.get(self.watch)
            self.assertNotContains(resp, 'data-sign-window')
            self.assertNotContains(resp, 'js/avatar.js')
            self.assertEqual(self.client.get(self.json).status_code, 404)

    def test_profile_setting_controls_default_visibility(self):
        User.objects.filter(pk=self.student.pk).update(sign_by_default=False)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(self.watch), 'data-default="0"')

    def test_unpublished_video_track_is_hidden(self):
        Video.objects.filter(pk=self.video.pk).update(is_published=False)
        self.assertEqual(self.client.get(self.json).status_code, 404)


class GestureDictionaryPageTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('load_gestures', stdout=StringIO())

    def test_lists_gestures_by_topic(self):
        resp = self.client.get(reverse('sign_dictionary'))
        self.assertContains(resp, 'data-gloss="УНИВЕРСИТЕТ"')
        self.assertContains(resp, 'dict-topic')
        self.assertEqual(resp.context['total'], Gesture.objects.count())

    def test_search_by_word_and_synonym(self):
        resp = self.client.get(reverse('sign_dictionary'), {'word': 'универ'})
        self.assertContains(resp, 'data-gloss="УНИВЕРСИТЕТ"')
        self.assertNotContains(resp, 'data-gloss="ЗДРАВСТВУЙТЕ"')
        resp = self.client.get(reverse('sign_dictionary'), {'word': 'zzzz'})
        self.assertContains(resp, 'Ничего не найдено')
