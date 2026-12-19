import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App, password
from materials import demo

ROOT = Path(__file__).resolve().parents[1]


class Admin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        (self.home / "work").mkdir()
        for p in [
            patch("app.HOME", self.home),
            patch("app.MODE", "work"),
            patch("app.DEMO", False),
            patch("app.Voice.speak"),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.events = []
        self.app = App(lambda **e: self.events.append(e))
        salt = os.urandom(16)
        (self.home / "access").write_bytes(salt + password("учебная фраза", salt))

    def login(self):
        self.app.event(dict(op="login", password="учебная фраза"))
        self.assertTrue(self.app.admin)

    def test_protection(self):
        self.app.event(dict(op="login", password="не тот пароль"))
        self.assertFalse(self.app.admin)
        self.app.event(dict(op="publish", data=demo(ROOT), approve=True))
        self.assertEqual(self.app.index.v, 0)

    def test_approval_export(self):
        self.login()
        e = dict(op="publish", data=demo(ROOT), approve=False)
        self.app.event(e)
        self.assertEqual(self.app.index.v, 0)
        e.update(approve=True)
        self.app.event(e)
        self.assertEqual(self.app.index.v, 1)
        self.app.event(dict(op="export"))
        bundle = self.home / "work/base-1.json"
        self.app.event(dict(op="import", kind="bundle", path=bundle))
        self.assertEqual(self.events[-1]["draft"], e["data"])
        with patch("app.MODE", "demo"), self.assertRaises(ValueError):
            self.app.event(dict(op="import", kind="bundle", path=bundle))

    def test_no_history(self):
        self.login()
        self.app.event(dict(op="publish", data=demo(ROOT), approve=True))
        self.app.event(dict(op="exit"))
        q = "уникальная тестовая строка 12345"
        self.app.event(dict(op="query", q=q))
        time.sleep(0.1)
        for p in self.home.rglob("*"):
            if p.is_file():
                self.assertNotIn(q.encode(), p.read_bytes())

    def test_ocr(self):
        from pypdf import PdfWriter

        from materials import read

        p = self.home / "scan.pdf"
        w = PdfWriter()
        w.add_blank_page(width=100, height=100)
        w.write(str(p))
        with self.assertRaisesRegex(ValueError, "OCR"):
            read(p, "law")
