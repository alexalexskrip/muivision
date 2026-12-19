"""Перевод в глоссы языковой моделью: проверка ответа, запасной вариант, выбор движка."""

import json
from unittest import mock

from django.test import SimpleTestCase, override_settings

from . import gloss, gloss_llm, llm

DICT = gloss.Dictionary.from_rows([
    ('ЗДРАВСТВУЙТЕ', 'здравствуйте', '', 900),
    ('СТУДЕНТ', 'студент', '', 600),
    ('СЕГОДНЯ', 'сегодня', '', 600),
    ('ЛЕКЦИЯ', 'лекция', '', 700),
    ('ДАННЫЕ', 'данные', '', 700),
    ('ХРАНИТЬ', 'хранить', 'храниться', 700),
    ('ГДЕ', 'где', '', 500),
    ('БАЗА-ДАННЫХ', 'база данных', '', 900),
])

SEGMENTS = [
    {'start': 0.0, 'end': 3.0, 'text': 'Здравствуйте, студенты! Сегодня лекция.'},
    {'start': 3.5, 'end': 6.0, 'text': 'Где хранятся данные?'},
]

LLM_ON = dict(LLM_API_KEY='test', LLM_BASE_URL='https://llm.test/v1', LLM_MODEL='m', LLM_BATCH=20,
              LLM_WORKERS=1, GLOSS_ENGINE='llm')


def answer(segments):
    return json.dumps({'segments': [{'n': n, 'glosses': g} for n, g in segments]}, ensure_ascii=False)


INFO = {'seconds': 1.0, 'prompt_tokens': 10, 'completion_tokens': 5}


@override_settings(**LLM_ON)
class LLMGlossTest(SimpleTestCase):
    def run_with(self, reply):
        with mock.patch.object(llm, 'chat', return_value=(reply, INFO)) as chat:
            result, metrics = gloss_llm.translate_segments([dict(s) for s in SEGMENTS], DICT)
        return result, metrics, chat

    def texts(self, result):
        return [gloss.glosses_to_text([g for g in result if g['segment'] == n]) for n in range(len(SEGMENTS))]

    def test_model_answer_is_used_and_timed(self):
        result, metrics, chat = self.run_with(
            '```json\n' + answer([(0, 'ЗДРАВСТВУЙТЕ СТУДЕНТ СЕГОДНЯ ЛЕКЦИЯ'), (1, 'ДАННЫЕ ХРАНИТЬ ГДЕ')]) + '\n```')
        self.assertEqual(self.texts(result), ['ЗДРАВСТВУЙТЕ СТУДЕНТ СЕГОДНЯ ЛЕКЦИЯ', 'ДАННЫЕ ХРАНИТЬ ГДЕ'])
        self.assertEqual(metrics['engine'], 'llm')
        self.assertEqual(metrics['llm_segments'], 2)
        self.assertEqual(metrics['coverage'], 1.0)
        # словарь передаётся модели, тайминг — по словам: жесты не раньше начала реплики и по порядку
        self.assertIn('ХРАНИТЬ', chat.call_args.args[0][0]['content'])
        second = [g for g in result if g['segment'] == 1]
        self.assertTrue(all(g['start'] >= 3.5 and g.get('q') for g in second))
        self.assertEqual(sorted(g['start'] for g in result), [g['start'] for g in result])

    def test_invented_words_become_fingerspelling(self):
        result, metrics, _ = self.run_with(answer([(0, 'ЗДРАВСТВУЙТЕ студенты КОМПЬЮТЕР #SQL 2026 НЕ'),
                                                  (1, 'ДАННЫЕ ГДЕ')]))
        first = self.texts(result)[0]
        self.assertEqual(first, 'ЗДРАВСТВУЙТЕ СТУДЕНТ #КОМПЬЮТЕР #SQL 2026 НЕ')
        self.assertIn('компьютер', metrics['unknown'])

    def test_missing_segment_falls_back_to_rules(self):
        result, metrics, _ = self.run_with(answer([(0, 'ЗДРАВСТВУЙТЕ СТУДЕНТ')]))
        self.assertEqual(metrics['llm_segments'], 1)
        self.assertEqual(metrics['rules_segments'], 1)
        self.assertEqual(self.texts(result)[1], 'ХРАНИТЬ ДАННЫЕ ГДЕ')   # правила

    def test_service_error_falls_back_to_rules(self):
        with mock.patch.object(llm, 'chat', side_effect=llm.LLMError('нет связи')):
            glosses, metrics, version = gloss_llm.translate([dict(s) for s in SEGMENTS], DICT)
        self.assertEqual(metrics['engine'], 'rules')
        self.assertEqual(version, 'rules-v1')
        self.assertEqual(metrics['llm_errors'], ['нет связи'])
        self.assertTrue(glosses)

    def test_garbage_answer_falls_back(self):
        _, metrics, _ = self.run_with('извините, не могу')
        self.assertEqual(metrics['engine'], 'rules')

    def test_version_names_model(self):
        with mock.patch.object(llm, 'chat', return_value=(answer([(0, 'СТУДЕНТ'), (1, 'ГДЕ')]), INFO)):
            _, _, version = gloss_llm.translate([dict(s) for s in SEGMENTS], DICT)
        self.assertEqual(version, 'llm-v1:m')


class EngineChoiceTest(SimpleTestCase):
    @override_settings(LLM_API_KEY='', LLM_BASE_URL='', LLM_MODEL='', GLOSS_ENGINE='llm')
    def test_not_configured_uses_rules_without_network(self):
        with mock.patch('urllib.request.urlopen') as urlopen:
            _, metrics, version = gloss_llm.translate([dict(s) for s in SEGMENTS], DICT)
        urlopen.assert_not_called()
        self.assertEqual((metrics['engine'], version), ('rules', 'rules-v1'))

    @override_settings(**{**LLM_ON, 'GLOSS_ENGINE': 'rules'})
    def test_rules_engine_setting(self):
        with mock.patch.object(llm, 'chat') as chat:
            gloss_llm.translate([dict(s) for s in SEGMENTS], DICT)
        chat.assert_not_called()

    def test_extract_json(self):
        self.assertEqual(llm.extract_json('Вот ответ: {"a": 1} — готово'), {'a': 1})
        with self.assertRaises(llm.LLMError):
            llm.extract_json('нет')

    @override_settings(**LLM_ON)
    def test_http_error_is_reported_without_retry(self):
        import io
        import urllib.error
        err = urllib.error.HTTPError('u', 401, 'Unauthorized', {}, io.BytesIO(b'bad key'))
        with mock.patch('urllib.request.urlopen', side_effect=err) as urlopen:
            with self.assertRaisesRegex(llm.LLMError, '401'):
                llm.chat([{'role': 'user', 'content': 'x'}])
        self.assertEqual(urlopen.call_count, 1)
