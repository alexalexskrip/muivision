from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.ai.models import Gesture
from apps.catalog.models import Course, Lesson
from apps.videos.models import Progress, Video

User = get_user_model()


class ModelsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.student = User.objects.get(email='student1@muiv.ru')
        cls.lesson = Lesson.objects.filter(course__title__startswith='Основы').first()

    def make_video(self, **kw):
        return Video(title='Тест', uploaded_by=self.teacher, lesson=self.lesson,
                     file='videos/original/x.mp4', **kw)

    def test_seed_is_idempotent(self):
        before = (User.objects.count(), Course.objects.count(), Lesson.objects.count(), Gesture.objects.count())
        call_command('seed_demo', stdout=StringIO())
        after = (User.objects.count(), Course.objects.count(), Lesson.objects.count(), Gesture.objects.count())
        self.assertEqual(before, after)

    def test_roles(self):
        self.assertTrue(self.teacher.is_teacher)
        self.assertFalse(self.student.is_teacher)
        self.assertTrue(User.objects.get(email='moderator@muiv.ru').is_moderator)

    def test_video_defaults_and_course(self):
        video = self.make_video(duration_seconds=3725)
        video.save()
        self.assertEqual(video.status, Video.Status.UPLOADED)
        self.assertEqual(video.moderation_status, Video.Moderation.PENDING)
        self.assertFalse(video.is_published)
        self.assertEqual(video.course, self.lesson.course)
        self.assertEqual(video.duration_display, '1:02:05')
        self.assertFalse(video.has_sign_translation)

    def test_progress_unique_per_user_video(self):
        video = self.make_video()
        video.save()
        Progress.objects.create(user=self.student, video=video, current_position_seconds=10)
        with self.assertRaises(IntegrityError):
            Progress.objects.create(user=self.student, video=video)

    def test_bad_extension_rejected(self):
        video = Video(title='x', uploaded_by=self.teacher,
                      file=SimpleUploadedFile('lecture.exe', b'0'))
        with self.assertRaises(ValidationError):
            video.full_clean()
