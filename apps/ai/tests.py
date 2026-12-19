"""распознавание речи, форматы субтитров, редактор субтитров в студии."""

import os
import shutil
import subprocess
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.ai import asr, vtt
from apps.ai.models import Subtitle
from apps.catalog.models import Lesson
from apps.videos.models import ProcessingJob, Video
from apps.videos.processing import pipeline
from apps.videos.processing.ffmpeg import MediaError

User = get_user_model()
HAS_FFMPEG = bool(shutil.which(settings.FFMPEG_BINARY))


class LineBreakingTest(unittest.TestCase):
    def test_balance_avoids_orphan_word(self):
        text = 'The primary key uniquely identifies every row.'
        self.assertEqual(asr.balance(text), 'The primary key uniquely\nidentifies every row.')
        self.assertEqual(asr.balance('Короткая фраза.'), 'Короткая фраза.')

    def test_split_long_segment_by_word_times(self):
        words = [f'слово{i}' for i in range(30)]          # ≈ 210 символов → несколько реплик
        seg = {'start': 0.0, 'end': 30.0, 'text': ' '.join(words), 'confidence': 0.9,
               'words': [{'start': i, 'end': i + 1, 'word': w} for i, w in enumerate(words)]}
        out = asr.split_for_screen([seg])
        self.assertGreater(len(out), 1)
        for cue in out:
            lines = cue['text'].split('\n')
            self.assertLessEqual(len(lines), asr.MAX_LINES)
            self.assertTrue(all(len(line) <= asr.MAX_LINE for line in lines))
            # граница реплики совпадает с концом её последнего слова
            self.assertEqual(cue['end'], cue['words'][-1]['end'])
            self.assertEqual(len(cue['words']), len(cue['text'].split()))
        self.assertEqual(out[0]['start'], 0.0)
        self.assertEqual(out[-1]['end'], 30.0)
        self.assertEqual(' '.join(c['text'].replace('\n', ' ') for c in out), seg['text'])

    def test_split_without_words_is_proportional(self):
        seg = {'start': 10.0, 'end': 20.0, 'text': 'а ' * 60}
        out = asr.split_for_screen([seg])
        self.assertGreater(len(out), 1)
        self.assertTrue(all(b['start'] == a['end'] for a, b in zip(out, out[1:])))
        self.assertEqual(out[-1]['end'], 20.0)

    def test_confidence_weighted_by_duration(self):
        r = asr.AsrResult('ru', 10, [{'start': 0, 'end': 1, 'text': 'а', 'confidence': 0.2},
                                     {'start': 1, 'end': 10, 'text': 'б', 'confidence': 1.0}])
        self.assertAlmostEqual(r.confidence, 0.92)
        self.assertEqual(r.transcript, 'а б')


class SubtitleFormatTest(unittest.TestCase):
    VTT = ('﻿WEBVTT\n\nNOTE комментарий\n\nintro\n00:00:01.000 --> 00:00:02.500 align:center\n'
           '<v Петров>Добрый <b>день</b>\n\n2\n00:01:02.5 --> 00:01:04.000\nвторая\nстрока\n')

    def test_parse_vtt(self):
        segs = vtt.parse(self.VTT)
        self.assertEqual(segs[0], {'start': 1.0, 'end': 2.5, 'text': 'Добрый день', 'speaker': 'Петров'})
        self.assertEqual(segs[1], {'start': 62.5, 'end': 64.0, 'text': 'вторая\nстрока'})

    def test_parse_srt_and_roundtrip(self):
        srt = '1\r\n00:00:01,000 --> 00:00:02,000\r\nраз\r\n\r\n2\r\n00:00:03,000 --> 00:00:04,250\r\nдва\r\n'
        segs = vtt.parse(srt)
        self.assertEqual([s['text'] for s in segs], ['раз', 'два'])
        self.assertEqual(vtt.parse(vtt.segments_to_vtt(segs)), segs)
        self.assertIn('00:00:03,000 --> 00:00:04,250', vtt.segments_to_srt(segs))
        self.assertEqual(vtt.segments_to_text(segs), '[0:01] раз\n[0:03] два\n')

    def test_parse_errors(self):
        for bad in ('', 'WEBVTT\n\n', 'WEBVTT\n\n00:00:05.000 --> 00:00:01.000\nназад',
                    'WEBVTT\n\nxx --> yy\nтекст'):
            with self.assertRaises(vtt.SubtitleFormatError, msg=bad):
                vtt.parse(bad)


class StubAndEngineTest(TestCase):
    @override_settings(ASR_ENGINE='nope')
    def test_unknown_engine(self):
        with self.assertRaises(MediaError):
            asr.get_engine()

    @unittest.skipUnless(HAS_FFMPEG, 'нужен FFmpeg')
    @override_settings(ASR_ENGINE='stub')
    def test_transcribe_video_with_stub(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / 'a.mp4'
            subprocess.run([settings.FFMPEG_BINARY, '-y', '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=300:duration=9', '-c:a', 'aac', str(clip)], check=True)
            progress = []
            res = asr.transcribe_video(clip, 9, 'ru', progress.append)
        self.assertEqual([s['text'] for s in res.segments], ['Фраза номер 1.', 'Фраза номер 2.'])
        self.assertTrue(progress and progress[-1] <= 1)

    def test_extract_audio_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / 'x.mp4'
            bad.write_bytes(b'not a video')
            with self.assertRaises(MediaError):
                asr.extract_audio(bad, Path(tmp) / 'a.wav')


@unittest.skipUnless(os.environ.get('RUN_WHISPER_TESTS') == '1', 'RUN_WHISPER_TESTS=1 — тест настоящей модели (долго)')
class WhisperIntegrationTest(unittest.TestCase):
    def test_load_and_transcribe_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / 's.mp4'
            subprocess.run([settings.FFMPEG_BINARY, '-y', '-v', 'error', '-f', 'lavfi', '-i',
                            'anullsrc=r=16000:cl=mono', '-t', '5', '-c:a', 'aac', str(clip)], check=True)
            with override_settings(ASR_ENGINE='whisper'):
                res = asr.transcribe_video(clip, 5, 'ru')
        self.assertEqual(res.segments, [])  # тишина — без «галлюцинаций» благодаря VAD


@override_settings(ASR_ENGINE='stub', VIDEO_PROCESSING_MODE='worker')
class AsrJobTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.other_teacher = User.objects.get(email='kuznetsova@muiv.ru')
        cls.student = User.objects.get(email='student1@muiv.ru')
        lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()
        cls.video = Video.objects.create(title='Лекция', uploaded_by=cls.teacher, lesson=lesson,
                                         file='videos/original/x.mp4', duration_seconds=20,
                                         status=Video.Status.READY, hls_path='videos/hls/x/master.m3u8')

    def fake_result(self, language='ru', texts=('Новый текст.',)):
        segs = [{'start': i * 2.0, 'end': i * 2.0 + 1.5, 'text': t, 'confidence': 0.5} for i, t in enumerate(texts)]
        res = asr.AsrResult(language, 20, segs, 'stub')
        res.elapsed = 2.0
        return res

    def run_asr(self, result):
        job = pipeline.enqueue(self.video, ProcessingJob.Kind.ASR)
        with mock.patch.object(asr, 'transcribe_video', return_value=result):
            pipeline.run_job(job.pk)
        job.refresh_from_db()
        return job

    def test_creates_subtitles_and_metrics(self):
        job = self.run_asr(self.fake_result())
        self.assertEqual(job.status, ProcessingJob.Status.DONE)
        self.assertEqual(job.metrics['realtime_factor'], 10.0)
        sub = Subtitle.objects.get(video=self.video)
        self.assertEqual((sub.source, sub.transcript, sub.confidence), ('asr', 'Новый текст.', 0.5))
        self.video.refresh_from_db()
        self.assertEqual(self.video.status, Video.Status.READY)  # статус видео не трогается

    def test_does_not_overwrite_human_edits(self):
        Subtitle.objects.create(video=self.video, source=Subtitle.Source.EDITED, transcript='Исправлено',
                                segments=[{'start': 0, 'end': 1, 'text': 'Исправлено'}])
        job = self.run_asr(self.fake_result())
        self.assertEqual(job.metrics['skipped'], 'субтитры исправлены вручную')
        self.assertEqual(Subtitle.objects.get(video=self.video).transcript, 'Исправлено')

    def test_language_change_replaces_old_auto_subtitles(self):
        self.run_asr(self.fake_result('ru'))
        self.run_asr(self.fake_result('en', ('Hello.',)))
        self.assertEqual(list(self.video.subtitles.values_list('language', flat=True)), ['en'])

    def test_failure_keeps_video_playable(self):
        job = pipeline.enqueue(self.video, ProcessingJob.Kind.ASR)
        with mock.patch.object(asr, 'transcribe_video', side_effect=MediaError('Не удалось извлечь звук из видео.')):
            pipeline.run_job(job.pk)
        job.refresh_from_db()
        self.video.refresh_from_db()
        self.assertEqual(job.status, ProcessingJob.Status.FAILED)
        self.assertEqual(self.video.status, Video.Status.READY)
        self.client.force_login(self.teacher)
        page = self.client.get(reverse('studio'))
        self.assertContains(page, 'Распознавание речи: ошибка')
        self.assertContains(page, 'Повторить распознавание')

    def test_language_auto(self):
        Video.objects.filter(pk=self.video.pk).update(speech_language='auto')
        self.video.refresh_from_db()
        job = pipeline.enqueue(self.video, ProcessingJob.Kind.ASR)
        with mock.patch.object(asr, 'transcribe_video', return_value=self.fake_result()) as m:
            pipeline.run_job(job.pk)
        self.assertIsNone(m.call_args.args[2])

    def test_rerun_view(self):
        url = reverse('studio_asr', args=[self.video.uid])
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.post(url).status_code, 404)  # чужое видео
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.teacher)
        self.client.post(url)
        self.client.post(url)  # повторное нажатие не плодит задачи
        self.assertEqual(self.video.jobs.filter(kind=ProcessingJob.Kind.ASR).count(), 1)
        self.assertContains(self.client.get(reverse('studio')), 'Распознавание речи: в очереди')


class SubtitleEditorTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.teacher = User.objects.get(email='petrov@muiv.ru')
        cls.other_teacher = User.objects.get(email='kuznetsova@muiv.ru')
        lesson = Lesson.objects.filter(course__teacher=cls.teacher).first()
        cls.video = Video.objects.create(title='Лекция', uploaded_by=cls.teacher, lesson=lesson,
                                         file='videos/original/x.mp4', duration_seconds=20,
                                         status=Video.Status.READY)
        cls.sub = Subtitle.objects.create(
            video=cls.video, source=Subtitle.Source.ASR, model_version='stub',
            segments=[{'start': 1, 'end': 2, 'text': 'раз', 'confidence': 0.4,
                       'words': [{'start': 1, 'end': 2, 'word': 'раз'}]},
                      {'start': 3, 'end': 4, 'text': 'два', 'confidence': 0.9}])

    def setUp(self):
        self.client.force_login(self.teacher)
        self.url = reverse('studio_subtitles', args=[self.video.uid])

    def test_page(self):
        resp = self.client.get(self.url)
        self.assertContains(resp, 'Реплик с низкой уверенностью распознавания: <strong>1</strong>')
        self.assertContains(resp, 'data-low="0.6"')            # без локализации — для JS
        self.assertContains(resp, '00:00:01.000 --&gt; 00:00:02.000')  # текст WebVTT для работы без JS
        self.assertContains(resp, 'id="cues-data"')
        self.client.force_login(self.other_teacher)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_save_marks_edited_and_keeps_word_times(self):
        body = 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nраз\n\n00:00:03.000 --> 00:00:04.000\nдва исправлено\n'
        resp = self.client.post(self.url, {'language': 'ru', 'vtt': body})
        self.assertEqual(resp.status_code, 302)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.source, Subtitle.Source.EDITED)
        self.assertEqual(self.sub.transcript, 'раз два исправлено')
        self.assertIn('words', self.sub.segments[0])           # не менялась — детали сохранились
        self.assertNotIn('confidence', self.sub.segments[1])   # исправлена человеком

    def test_save_errors_keep_user_text(self):
        body = 'WEBVTT\n\n00:00:05.000 --> 00:00:01.000\nназад во времени\n'
        resp = self.client.post(self.url, {'language': 'ru', 'vtt': body})
        self.assertContains(resp, 'конец раньше начала')
        self.assertContains(resp, 'назад во времени')
        body = 'WEBVTT\n\n00:01:00.000 --> 00:01:02.000\nпосле конца видео\n'
        self.assertContains(self.client.post(self.url, {'language': 'ru', 'vtt': body}), 'а видео длится')

    def test_upload_file_and_download(self):
        upload_url = reverse('studio_subtitles_upload', args=[self.video.uid])
        f = SimpleUploadedFile('en.srt', '1\n00:00:01,000 --> 00:00:03,000\nHello\n'.encode('utf-8'))
        self.client.post(upload_url, {'language': 'en', 'file': f})
        en = self.video.subtitles.get(language='en')
        self.assertEqual((en.source, en.transcript), ('manual', 'Hello'))
        bad = SimpleUploadedFile('x.txt', b'hello')
        resp = self.client.post(upload_url, {'language': 'en', 'file': bad}, follow=True)
        self.assertContains(resp, 'Нужен файл .vtt или .srt.')

        resp = self.client.get(reverse('studio_subtitles_download', args=[self.video.uid, 'ru', 'srt']))
        self.assertEqual(resp['Content-Type'], 'application/x-subrip; charset=utf-8')
        self.assertIn('attachment', resp['Content-Disposition'])
        self.assertIn('00:00:01,000 --> 00:00:02,000', resp.content.decode())
        self.assertEqual(self.client.get(reverse('studio_subtitles_download',
                                                 args=[self.video.uid, 'ru', 'exe'])).status_code, 404)

    def test_delete(self):
        self.client.post(self.url, {'language': 'ru', 'action': 'delete'})
        self.assertFalse(self.video.subtitles.exists())

    def test_transcript_on_watch_page(self):
        Video.objects.filter(pk=self.video.pk).update(is_published=True, moderation_status='approved')
        resp = self.client.get(self.video.get_absolute_url())
        self.assertContains(resp, 'Расшифровка лекции')
        self.assertContains(resp, 'data-seek-to="1">0:01</button>')
