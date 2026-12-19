"""Regression inputs include synthetic recognition errors, never visitor recordings."""

import json
import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, demo
from session import Dialogue
from training import Guide
from app import no_network


class Delivery(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.path = Path(home.name)
        self.d = Dialogue(
            Index(
                Store(self.path / "test.db"),
                new=demo(Path(__file__).resolve().parents[1]),
            ),
            True,
        )

    def test_unresolved_location(self):
        for transcript in (
            "где участок сорок пять москве",
            "участок 45 в Семее",
            "назови кандидатов и",
            "кандидаты по кругу восток",
            "кандидаты по округу Запад",
        ):
            with self.subTest(transcript=transcript):
                self.d.reset()
                self.d.respond(transcript)
                self.assertFalse(self.d.last.source)

    def test_ordinal_city(self):
        self.d.respond("Участок 123")
        self.assertIn("Янтарск", self.d.respond("Қазақша жауап беріңіз"))
        self.assertIn("Лунная", self.d.respond("Екінші қала"))
        self.d.respond("Ответь по-русски")
        self.assertIn("Лунная", self.d.respond("Повтори"))
        self.assertIn("запись 2", self.d.respond("Источник"))

    def test_guide_opt_in(self):
        guide = Guide(self.path)
        guide.step("start", "kk")
        guide.step("pass", "kk")
        guide.cancel()
        self.assertFalse(guide.file.exists())
        guide.step("start", "ru")
        for _ in range(4):
            guide.step("fail", "ru")
        self.assertFalse(guide.file.exists())
        guide.step("save", "ru")
        saved = json.loads(guide.file.read_text())
        self.assertEqual(saved, dict(version=1, lang="ru", results=["fail"] * 4))
        self.assertFalse(guide.answers)

    def test_audit(self):
        for op in (
            "socket.connect",
            "socket.bind",
            "socket.getaddrinfo",
            "socket.sendto",
        ):
            with self.assertRaises(PermissionError):
                no_network(op, ())

    def test_end_discards_location(self):
        self.d.respond("Участок 123")
        self.d.respond("Второй")
        self.d.respond("Қазақша")
        self.d.respond("Әңгімені аяқтаңыз")
        self.assertFalse(
            self.d.lang or self.d.last.source or self.d.parts or self.d.context
        )
        self.assertNotIn("Лунная", self.d.respond("Қайталаңыз"))

    def test_negatives_are_not_controls(self):
        self.d.respond("Қазақша")
        self.d.respond("Кандидаттар тізімі")
        for phrase in (
            "Жалғастырмаңыз",
            "Тоқтатпаңыз",
            "Қайталамаңыз",
            "Жалғастырмақ",
            "Не продолжай",
        ):
            self.assertNotIn("Данияр", self.d.respond(phrase))
            self.assertEqual(self.d.action, "refuse")
            self.assertEqual(self.d.lang, "kk")
        self.assertIn("Данияр", self.d.respond("Жалғастырыңыз"))
