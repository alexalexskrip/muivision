"""перевод текста в глоссы РЖЯ, словарь жестов, задача глоссирования, правка в студии."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.ai import gloss
from apps.ai.management.commands.load_gestures import parse_dictionary
from apps.ai.models import Gesture, SignTrack, Subtitle
from apps.catalog.models import Lesson
from apps.videos.models import ProcessingJob, Video
from apps.videos.processing import pipeline

User = get_user_model()


def gl(text, start=0.0, end=10.0, words=None, dictionary=None):
    seg = {'start': start, 'end': end, 'text': text}
    if words:
        seg['words'] = words
    result, metrics = gloss.translate_segments([seg], dictionary or GlossRulesTest.dictionary)
    return result, metrics


def glosses(text, **kw):
    return gloss.glosses_to_text(gl(text, **kw)[0])


class GlossRulesTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('load_gestures', stdout=StringIO())
        cls.dictionary = gloss.Dictionary.from_db()

    def test_dictionary_file_is_consistent(self):
        rows = parse_dictionary()
        glosses_ = [r['gloss'] for r in rows]
        self.assertEqual(len(glosses_), len(set(glosses_)), 'глоссы в словаре не должны повторяться')
        self.assertGreater(len(rows), 200)
        self.assertTrue(all(r['lemma'] and r['topic'] for r in rows))

    def test_lemmas_and_function_words(self):
        # падежи и спряжения уходят, предлог «на» опускается
        self.assertEqual(glosses('Здравствуйте, уважаемые студенты.'), 'ЗДРАВСТВУЙТЕ УВАЖАТЬ СТУДЕНТ')
        self.assertEqual(glosses('Студенты пишут на лекции.'), 'СТУДЕНТ ПИСАТЬ ЛЕКЦИЯ')

    def test_tense_markers(self):
        self.assertEqual(glosses('Вчера мы изучали таблицы.'), 'ВЧЕРА МЫ РАЗБИРАТЬ БЫЛО ТАБЛИЦА')
        self.assertEqual(glosses('Завтра мы рассмотрим запросы.'), 'ЗАВТРА МЫ БУДЕТ СМОТРЕТЬ ЗАПРОС')
        # связка «быть» в настоящем не переводится, «будет» — только маркер
        # без глагола будущего времени маркер встаёт в начало предложения
        self.assertEqual(glosses('Экзамен будет завтра.'), 'БУДЕТ ЭКЗАМЕН ЗАВТРА')

    def test_negation_kept_before_word(self):
        self.assertEqual(glosses('Я не читаю книгу.'), 'Я НЕ ЧИТАТЬ КНИГА')
        # у некоторых глаголов в РЖЯ отдельный отрицательный жест — он из словаря
        self.assertEqual(glosses('Я не понимаю вопрос.'), 'Я НЕ-ПОНИМАТЬ ВОПРОС')

    def test_question_word_moves_to_end(self):
        self.assertEqual(glosses('Где хранятся данные?'), 'ХРАНИТЬ ДАННЫЕ ГДЕ')
        self.assertEqual(glosses('Что такое база данных?'), 'БАЗА-ДАННЫХ ЧТО')
        # не вопрос — порядок сохраняется
        self.assertEqual(glosses('Где хранятся данные, неизвестно.')[:3], 'ГДЕ')

    def test_question_flag_for_eyebrows(self):
        # немануальный маркер вопроса: аватар поднимает брови на всех жестах вопроса
        result, _ = gl('Где хранятся данные? Данные хранятся в таблице.')
        flags = [(g['gloss'], bool(g.get('q'))) for g in result]
        self.assertTrue(all(q for g, q in flags[:3]), flags)
        self.assertFalse(any(q for g, q in flags[3:]), flags)

    def test_phrases_have_priority(self):
        self.assertEqual(glosses('Это база данных.'), 'ЭТО БАЗА-ДАННЫХ')
        self.assertEqual(glosses('Потому что это важно.'), 'ПОТОМУ-ЧТО ЭТО ВАЖНО')

    def test_fingerspelling_numbers_and_unknown(self):
        result, metrics = gl('Профессор Петров рассказал про SQL в 2026 году и про нормализацию.')
        text = gloss.glosses_to_text(result)
        self.assertIn('#ПЕТРОВ', text)          # фамилия — дактилем, как написано
        self.assertIn('#SQL', text)             # латиница
        self.assertIn('2026', text)             # число
        self.assertIn('#НОРМАЛИЗАЦИЯ', text)    # незнакомое слово — в начальной форме
        sql = next(g for g in result if g['gloss'] == 'SQL')
        self.assertEqual((sql['kind'], sql['alphabet'], sql['fingerspell']), ('fingerspell', 'lat', True))
        self.assertEqual(metrics['unknown'], ['нормализация'])  # имена в список «добавить в словарь» не идут
        self.assertLess(metrics['coverage'], 1)

    def test_timing_follows_words_and_stays_in_window(self):
        words = [{'start': 0.0, 'end': 0.4, 'word': 'Сегодня'}, {'start': 2.0, 'end': 2.5, 'word': 'лекция'}]
        result, metrics = gl('Сегодня лекция.', start=0, end=3, words=words)
        self.assertEqual([g['gloss'] for g in result], ['СЕГОДНЯ', 'ЛЕКЦИЯ'])
        self.assertEqual(result[1]['start'], 2.0)       # жест начинается вместе со словом
        self.assertTrue(all(g['end'] > g['start'] for g in result))
        self.assertEqual(metrics['avg_lag'], 0)

    def test_overfull_segment_is_sped_up_without_overlap(self):
        text = 'Студент преподаватель лекция экзамен задание тема курс книга текст слово правило'
        result, metrics = gl(text, start=0, end=3)
        self.assertGreater(metrics['max_speedup'], 1)
        self.assertLessEqual(metrics['max_speedup'], gloss.MAX_SPEEDUP)
        for a, b in zip(result, result[1:]):
            self.assertLessEqual(a['end'], b['start'])

    def test_text_roundtrip_for_manual_edit(self):
        items = gloss.text_to_glosses('студент #SQL 2026 БЫЛО НЕИЗВЕСТНОЕ', self.dictionary)
        self.assertEqual([g['kind'] for g in items], ['sign', 'fingerspell', 'number', 'marker', 'sign'])
        self.assertTrue(items[-1]['unknown'])
        self.assertNotIn('unknown', items[0])
        self.assertEqual(gloss.glosses_to_text(items), 'СТУДЕНТ #SQL 2026 БЫЛО НЕИЗВЕСТНОЕ')

    def test_load_gestures_is_idempotent_and_keeps_manual_fields(self):
        g = Gesture.objects.get(gloss='СТУДЕНТ')
        g.verified = True
        g.animation = {'frames': [1]}
        g.save()
        before = Gesture.objects.count()
        call_command('load_gestures', stdout=StringIO())
        g.refresh_from_db()
        self.assertEqual(Gesture.objects.count(), before)
        self.assertTrue(g.verified)
        self.assertEqual(g.animation, {'frames': [1]})


@override_settings(VIDEO_PROCESSING_MODE='worker')
class GlossJobTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.other_teacher = User.objects.get(email='kuznetsova@muiv.ru')
        lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()
        cls.video = Video.objects.create(title='Лекция', uploaded_by=cls.teacher, lesson=lesson,
                                         file='videos/original/x.mp4', duration_seconds=20,
                                         status=Video.Status.READY, is_published=True,
                                         moderation_status=Video.Moderation.APPROVED)
        Subtitle.objects.create(video=cls.video, language='ru', segments=[
            {'start': 0.5, 'end': 3, 'text': 'Здравствуйте, студенты.'},
            {'start': 3.5, 'end': 6, 'text': 'Сегодня лекция про SQL.'},
        ])

    def run_gloss(self, **params):
        job = pipeline.enqueue(self.video, ProcessingJob.Kind.GLOSS, **params)
        pipeline.run_job(job.pk)
        job.refresh_from_db()
        return job

    def set_mode(self, mode):
        Video.objects.filter(pk=self.video.pk).update(ai_mode=mode)
        self.video.refresh_from_db()

    def test_auto_mode_ready_and_visible(self):
        job = self.run_gloss()
        self.assertEqual(job.status, ProcessingJob.Status.DONE, job.error)
        track = SignTrack.objects.get(video=self.video)
        self.assertEqual(track.status, SignTrack.Status.READY)
        self.assertEqual(gloss.glosses_to_text(track.glosses), 'ЗДРАВСТВУЙТЕ СТУДЕНТ СЕГОДНЯ ЛЕКЦИЯ #SQL')
        self.assertEqual({g['segment'] for g in track.glosses}, {0, 1})
        self.assertEqual(job.metrics['fingerspelled'], 1)
        self.assertTrue(Video.objects.for_cards().get(pk=self.video.pk).has_sign_translation)

    def test_semi_mode_needs_approval(self):
        self.set_mode(Video.AIMode.SEMI)
        self.run_gloss()
        track = SignTrack.objects.get(video=self.video)
        self.assertEqual(track.status, SignTrack.Status.REVIEW)
        self.assertFalse(Video.objects.for_cards().get(pk=self.video.pk).has_sign_translation)
        self.client.force_login(self.teacher)
        self.client.post(reverse('studio_sign_approve', args=[self.video.uid]))
        track.refresh_from_db()
        self.assertEqual(track.status, SignTrack.Status.READY)

    def test_manual_mode_and_no_russian_subtitles_skip(self):
        self.set_mode(Video.AIMode.MANUAL)
        self.assertIn('ручной режим', self.run_gloss().metrics['skipped'])
        self.set_mode(Video.AIMode.AUTO)
        Subtitle.objects.filter(video=self.video).update(language='en')
        self.assertIn('нет русских субтитров', self.run_gloss().metrics['skipped'])
        self.assertFalse(SignTrack.objects.exists())

    def test_manual_edits_survive_unless_forced(self):
        self.run_gloss()
        SignTrack.objects.filter(video=self.video).update(edited_manually=True, glosses=[])
        self.assertEqual(self.run_gloss().metrics['skipped'], 'глоссы исправлены вручную')
        self.assertEqual(SignTrack.objects.get(video=self.video).glosses, [])
        self.run_gloss(force=True)
        track = SignTrack.objects.get(video=self.video)
        self.assertTrue(track.glosses)
        self.assertFalse(track.edited_manually)

    def test_asr_chains_to_gloss(self):
        self.assertEqual(pipeline.NEXT_STEP[ProcessingJob.Kind.ASR], ProcessingJob.Kind.GLOSS)

    def test_subtitle_edit_requeues_glosses(self):
        self.client.force_login(self.teacher)
        body = 'WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nСпасибо за внимание.\n'
        self.client.post(reverse('studio_subtitles', args=[self.video.uid]), {'language': 'ru', 'vtt': body})
        self.client.post(reverse('studio_subtitles', args=[self.video.uid]), {'language': 'ru', 'vtt': body})
        jobs = self.video.jobs.filter(kind=ProcessingJob.Kind.GLOSS, status=ProcessingJob.Status.QUEUED)
        self.assertEqual(jobs.count(), 1)  # без дублей в очереди

    def test_mode_change_updates_track_status(self):
        self.run_gloss()
        self.client.force_login(self.teacher)
        data = {'title': 'Лекция', 'description': '', 'lesson': self.video.lesson_id, 'category': '',
                'speech_language': 'ru', 'ai_mode': 'semi', 'tags_text': '', 'publish': 'on'}
        self.client.post(reverse('studio_edit', args=[self.video.uid]), data)
        self.assertEqual(SignTrack.objects.get(video=self.video).status, SignTrack.Status.REVIEW)

    def test_editor_page_and_manual_edit(self):
        self.run_gloss()
        url = reverse('studio_sign', args=[self.video.uid])
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.teacher)
        page = self.client.get(url)
        self.assertContains(page, 'value="ЗДРАВСТВУЙТЕ СТУДЕНТ"')
        self.assertContains(page, 'Покрытие словарём')
        self.client.post(url, {'seg-1': 'СЕГОДНЯ ЛЕКЦИЯ #МУИВ ЧЕПУХА', 'seg-0': 'ЗДРАВСТВУЙТЕ СТУДЕНТ', 'seg-99': 'X'})
        track = SignTrack.objects.get(video=self.video)
        self.assertTrue(track.edited_manually)
        seg1 = [g for g in track.glosses if g['segment'] == 1]
        self.assertEqual([g['gloss'] for g in seg1], ['СЕГОДНЯ', 'ЛЕКЦИЯ', 'МУИВ', 'ЧЕПУХА'])
        self.assertTrue(seg1[-1].get('unknown'))
        self.assertTrue(all(3.5 <= g['start'] < g['end'] <= 7.0 for g in seg1))  # в окне реплики
        self.assertEqual([g['gloss'] for g in track.glosses if g['segment'] == 0], ['ЗДРАВСТВУЙТЕ', 'СТУДЕНТ'])
        self.assertContains(self.client.get(url), 'gloss--unknown')
