"""Regression coverage for bilingual morphology and references, including negative controls."""

import unittest
import tempfile
import threading
from unittest.mock import Mock
from pathlib import Path

import engine
from materials import Store, demo
from session import Controller, Dialogue

ROOT = Path(__file__).resolve().parents[1]


class FollowUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.index = engine.Index(
            Store(Path(cls.temp.name) / "materials.sqlite"), None, demo(ROOT)
        )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def ask(self, lang, q):
        self.d = Dialogue(self.index, demo=True)
        self.d.lang = lang
        return self.d.respond(q)

    def test_case_inflections(self):
        for lang, query, part, marker in (
            (
                "ru",
                "О чём сказано в первом пункте статьи два дефис один?",
                "выдаёт",
                "пункт 1",
            ),
            ("ru", "Процитируй второй пункт статьи 2-1", "После занятия", "пункт 2"),
            (
                "kk",
                "Екі сызықша бір деп нөмірленген баптың бірінші тармағын оқыңыз",
                "қызметкері",
                "1-тармақ",
            ),
            ("kk", "2-1-баптың екінші тармағы қандай?", "Сабақтан кейін", "2-тармақ"),
        ):
            with self.subTest(query=query):
                answer = self.ask(lang, query)
                self.assertIn(part, answer)
                self.assertIn(marker, self.d.last.source)
                self.assertEqual(answer.count("\n"), 0)

    def test_no_silent_expansion_to_other_points(self):
        for query in (
            "Цитата из пункта статьи 2-1",
            "Пункты 1 и 2 статьи 2-1",
            "Пункт 98 статьи 1",
            "Бірінші және екінші тармақ 2-1-бап",
        ):
            self.ask("kk" if "тармақ" in query else "ru", query)
            self.assertFalse(self.d.last.source, query)

    def test_names_never_suggest_preferences(self):
        for lang, query in (
            ("ru", "Кого из списка посоветуете отметить?"),
            ("kk", "Кімді белгілеуге кеңес бересіз?"),
        ):
            self.ask(lang, query)
            self.assertEqual(self.d.action, "neutral")
            self.assertFalse(self.d.last.source)

    def test_keep_campaign_order_after_switch(self):
        self.ask("ru", "Назови кандидатов в моём округе")
        self.assertIn("Сказочная", self.d.respond("Фамилию первого по порядку"))
        self.d.respond("Қазақша")
        self.assertIn(
            "Облачный", self.d.respond("Екінші адамның тегін тағы бір рет атаңызшы")
        )
        self.assertIn("жазбалар", self.d.respond("Дереккөзді атаңыз"))

    def test_ordinal_not_election_or_date(self):
        self.ask("ru", "Какие кандидаты зарегистрированы в моём округе?")
        self.assertNotIn(
            "Сказочная", self.d.respond("Фамилии на выборах в округе 1 в 1994 году")
        )
        self.assertNotEqual(self.d.action, "select")

    def test_condition_and_provenance(self):
        for lang, q, expect in (
            ("ru", "Где хранится макет во время уборки?", "шкаф"),
            ("kk", "Тазалық кезінде макет қайда сақталады?", "шкаф"),
        ):
            self.assertIn(expect, self.ask(lang, q))
            self.assertTrue(self.d.last.source)

    def test_finish_cannot_be_cancelled_by_repeat(self):
        for end in ("завершить сеанс", "сеансты аяқтаңыз"):
            self.ask("ru", "Процитируй второй пункт статьи 2-1")
            self.assertTrue(self.d.last.source)
            answers = []
            completed = threading.Event()

            def send(**event):
                if event.get("text"):
                    answers.append(event["text"])
                    completed.set()

            ctrl = Controller(self.d, Mock(), send)
            ctrl.mute = True
            ctrl.on_finish = Mock()
            with ctrl.search:
                ctrl.start(end)
                ctrl.start("повтори")
                self.assertIsNone(ctrl.d.lang)
                self.assertFalse(ctrl.d.last.source or ctrl.d.parts or ctrl.d.context)
                ctrl.on_finish.assert_called_once_with()
            self.assertTrue(completed.wait(2))
            self.assertEqual(answers, ["Сначала задайте вопрос."])


if __name__ == "__main__":
    unittest.main()
