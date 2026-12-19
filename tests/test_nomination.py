"""A nomination and a registration may apply to different people."""

import tempfile
import unittest
from pathlib import Path
from engine import Index
from materials import Store, demo
from session import Dialogue


class NominationTests(unittest.TestCase):
    def setUp(self):
        db = tempfile.TemporaryDirectory()
        self.addCleanup(db.cleanup)
        data = demo(Path(__file__).resolve().parents[1])
        for material in data["materials"]:
            if material["type"] == "candidates":
                first, second = material["rows"][:2]
                first.update(status="nominated", nominated=True)
                second.update(status="registered", nominated=False)
        self.index = Index(Store(Path(db.name) / "index.sqlite"), new=data)

    def test_active_and_passive(self):
        for lang, questions in (
            ("ru", ("Кого выдвинули в кандидаты?", "Кто выдвинут кандидатом?")),
            ("kk", ("Кандидат ретінде кімдерді ұсынды?", "Кімдер кандидат болып ұсынылды?")),
        ):
            for q in questions:
                with self.subTest(q=q):
                    result = self.index.answer(q, lang=lang, demo=True)
                    self.assertEqual(result.args, (True,))
                    self.assertEqual(result.text.splitlines()[1:], ["Алина Сказочная"])

    def test_registration_and_ambiguous_request(self):
        for lang, simple, compound in (
            ("ru", "Назови зарегистрированных кандидатов", "Кого выдвинули и зарегистрировали кандидатом?"),
            ("kk", "Тіркелген кандидаттарды атаңыз", "Кімдер ұсынылды және тіркелді?"),
        ):
            response = self.index.answer(simple, lang=lang, demo=True)
            self.assertEqual(response.args, (False,))
            self.assertEqual(response.text.splitlines()[1:], ["Данияр Облачный"])
            self.assertFalse(self.index.answer(compound, lang=lang, demo=True).source)

    def test_only_source_after_language_switch(self):
        d = Dialogue(self.index, demo=True)
        d.respond("Қазақша")
        d.respond("Ұсынылған кандидаттардың тізімін атаңыз")
        d.respond("По-русски")
        self.assertEqual(d.last.args, (True,))
        self.assertIn("Алина", d.respond("Повтори"))
        source = d.last.source
        self.assertTrue(source)
        self.assertEqual(d.respond("На какой источник вы опирались, называя фамилии?"), source)
        self.assertEqual(d.action, "read_source")
        self.assertNotEqual(d.respond("На какой источник вы опирались, называя цены?"), source)
