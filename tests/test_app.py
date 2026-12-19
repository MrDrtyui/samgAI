import copy
import socket
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from engine import NO, NONE, Index
from evaluate import evaluate
from materials import Store, demo, read
from session import READY, Controller, Dialogue
from speech import Gate, pronounce

ROOT = Path(__file__).resolve().parents[1]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.store = Store(self.path / "db")
        self.data = demo(ROOT)
        self.ix = Index(self.store, new=self.data)
        self.d = Dialogue(self.ix, True)

    def test_cases(self):
        self.assertEqual(evaluate(), [])

    def test_dialog(self):
        for q, part in [
            ("Где находится участок", "номер"),
            ("Номер сто двадцать три", "городе"),
            ("в Янтарске", "Лунная"),
            ("назови источник", "запись 2"),
            ("где получить гарнитуру", "Наушники"),
            ("назови источник", "пункт 1"),
            ("прочитай полностью", "После занятия"),
        ]:
            self.assertIn(part, self.d.respond(q))

    def test_period(self):
        for t, ok in [
            ("2025-12-31T18:59", False),
            ("2025-12-31T19:00", True),
            ("2030-12-31T18:59", True),
            ("2030-12-31T19:00", False),
        ]:
            a = self.ix.answer(
                "кандидаты", now=datetime.fromisoformat(t).replace(tzinfo=timezone.utc)
            )
            self.assertEqual(a.campaign, ok)
            if ok:
                self.assertLess(a.text.index("Алина"), a.text.index("Данияр"))
                self.assertNotIn("Ирина", a.text)
            else:
                self.assertEqual(a.text, NONE)

    def test_empty(self):
        work = Index(Store(self.path / "work"))
        self.assertEqual(work.answer("статья 1").text, NO)
        self.assertEqual(work.answer("Кандидаты").text, NONE)

    def test_number(self):
        self.data.update(city="Лазурск", number="123")
        self.assertIn("Облачная", self.ix.answer("Где участок").text)
        self.assertEqual(self.ix.answer("мой участок").text, NO)

    def test_structure(self):
        t = self.d.respond("статья 1")
        self.assertNotIn("Сноска", t)
        self.assertNotIn("старую", t)
        self.assertLess(t.index("карта"), t.index("стекло"))
        self.assertLess(t.index("стекло"), t.index("буклет"))
        self.assertEqual(self.d.respond("статья 2"), NO)
        self.assertIn("буклет", self.d.respond("пункт 2 статьи 1"))

    def test_reset(self):
        self.d.respond("статья 1")
        self.d.pos = 2
        self.assertNotIn("Знакомство", self.d.respond("продолжи"))
        self.d.respond("быстрее")
        self.assertEqual(self.d.rate, 1)
        self.assertIn("учебные", self.d.respond("завершить сеанс"))
        self.assertEqual(
            (self.d.pos, self.d.rate, self.d.last.text, self.d.context),
            (0, 0, "", None),
        )

    def test_conflict(self):
        self.data["materials"].append(
            dict(self.data["materials"][-1], id="second", edition="2026-04-01")
        )
        ix = Index(self.store, new=self.data)
        self.assertEqual(ix.answer("статья 3").text, NO)
        self.assertEqual(ix.answer("тактильный макет").text, NO)

    def test_reindex(self):
        d = copy.deepcopy(self.data)
        d["materials"][-1]["edition"] = "2026-11-01"
        ix = Index(self.store, new=d)
        self.assertTrue(ix.d["materials"][0]["rows"][0]["review"])
        self.assertNotEqual(ix.answer("Кто выдаёт наушники").kind, "faq")
        d["materials"][-1]["enabled"] = False
        ix = Index(self.store, new=d)
        self.assertEqual(ix.answer("статья 1").text, NO)
        v, old, _ = self.store.load(True)
        self.assertEqual(v, 2)
        self.assertEqual(Index(self.store, new=old).answer("статья 1").kind, "law")

    def test_broken(self):
        for name in ("a.pdf", "a.docx", "a.txt"):
            p = self.path / name
            p.write_bytes(b"\xff\x00")
            with self.assertRaises(Exception):
                read(p, "law")
        d = copy.deepcopy(self.data)
        d["materials"][1]["rows"] = []
        with self.assertRaises(ValueError):
            Index(self.store, new=d)
        with self.assertRaises(Exception):
            self.store.publish(self.data, [object()], None)
        self.assertEqual(self.store.load()[0], 1)

    def test_docx(self):
        p = self.path / "a.docx"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr(
                "word/document.xml",
                '<d xmlns:w="test"><w:p><w:r><w:t>Статья 8-2. Тест</w:t></w:r></w:p><w:p><w:t>1. Учебный текст</w:t></w:p></d>',
            )
        self.assertEqual(read(p, "law")["rows"][1]["point"], "1")

    def test_offline(self):
        with patch.object(socket.socket, "connect", side_effect=AssertionError):
            self.assertIn("стекло", Index(self.store).answer("статья 1").text)

    def test_gate(self):
        for frames, valid in [
            ([0] * 120, False),
            ([0.1] * 400, False),
            ([0] * 10 + [0.05] * 15 + [0] * 30, True),
        ]:
            g = Gate()
            for f in frames:
                end = g.add(f)
            self.assertTrue(end)
            self.assertEqual(g.valid(), valid)

    def test_speech(self):
        self.assertEqual(
            pronounce("Статья 2-1, № 123, 2026-01-10, ул. Тест", {}),
            "статья 2 дефис 1,  номер  123, 10.01.2026, улица Тест",
        )

    def test_cancel(self):
        started = threading.Event()
        released = threading.Event()

        class Voice:
            def stop(self):
                pass

            def speak(self, *x):
                raise AssertionError()

        def slow(*args):
            started.set()
            released.wait(2)
            return self.ix.answer("статья 1").text

        events = []
        c = Controller(self.d, Voice(), lambda **e: events.append(e))
        with patch.object(Dialogue, "respond", slow):
            c.start("статья 1")
            self.assertTrue(started.wait(1))
            c.start("esc")
            released.set()
            with c.search:
                pass
        self.assertEqual(c.d.last.text, "")
        self.assertEqual(events[-1]["status"], READY)

    def test_interrupt(self):
        start = threading.Event()
        stopped = threading.Event()

        class Voice:
            def stop(self):
                pass

            def speak(self, s, rate, c):
                start.set()
                if c.wait(2):
                    stopped.set()

        c = Controller(self.d, Voice(), lambda **e: None)
        c.start("статья 1")
        self.assertTrue(start.wait(1))
        c.start("esc")
        self.assertTrue(stopped.wait(1))
        self.assertEqual(c.d.pos, 0)

    def test_idle(self):
        class Voice:
            def stop(self):
                pass

        c = Controller(self.d, Voice(), lambda **e: None)
        c.mute = True
        c.d.respond("статья 1")
        c.t -= 121
        c.status = "Слушаю"
        c.tick()
        self.assertFalse(c.warn)
        c.status = READY
        c.tick()
        time.sleep(0.05)
        self.assertTrue(c.warn)
        c.t -= 31
        c.tick()
        time.sleep(0.05)
        self.assertFalse(c.d.last.source)
