"""Embedded numbering in quoted editions is not a top-level citation."""

import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, empty, read
from session import Dialogue


class QuotedNumber(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name)
        d = empty()
        for lang, source in [
            (
                "ru",
                """Глава 18. Изменения
Статья 9-2. Переходные условия
До января действует следующая редакция другой статьи:
«1. Вход разрешён в главном зале.
2. Указатели расположены в библиотеке:
1) около окна;
2) перед лестницей.»
Сноска. Редакция.
Статья 10. Помещение
1. Библиотека закрыта.
2. Стол у двери.
""",
            ),
            (
                "kk",
                """18-тарау. Өзгерістер
9-2-бап. Өтпелі шарттар
Қаңтарға дейін басқа бап мынадай редакцияда қолданылады:
"1. Басты залға кіруге болады.
2. Көрсеткіштер кітапханада орналасқан:
1) терезенің жанында;
2) баспалдақтың алдында."
Ескерту. Редакция.
10-бап. Бөлме
1. Кітапхана жабық.
2. Үстел есік алдында.
""",
            ),
        ]:
            path = root / f"passage.{lang}.txt"
            path.write_text(source, "utf8")
            material = read(path, "law")
            material.update(source="Synthetic", edition="2026-01-01")
            d["materials"].append(material)
        cls.index = Index(Store(root / "ix.sqlite"), new=d)

    def test_no_isolated_quote_by_number_or_search(self):
        for lang, q in [
            ("ru", "пункт 2 статьи 9-2"),
            ("ru", "подпункт 1 пункта 2 статьи 9-2"),
            ("ru", "указатели расположены в библиотеке"),
            ("kk", "9-2-баптың 2-тармағы"),
            ("kk", "9-2-баптың 2-тармағының 1-тармақшасы"),
            ("kk", "көрсеткіштер кітапханада орналасқан"),
        ]:
            with self.subTest(q=q):
                a = self.index.answer(q, lang=lang)
                self.assertEqual(a.kind, "refuse")
                self.assertFalse(a.source or a.keys or a.full)

    def test_complete_passage_with_condition_and_correct_row_reference(self):
        for lang, q, condition, expected, normal in [
            ("ru", "статья 9-2", "До января", "строка 5", "статья 10 пункт 2"),
            ("kk", "9-2-бап", "Қаңтарға дейін", "5-жол", "10-баптың 2-тармағы"),
        ]:
            with self.subTest(lang=lang):
                d = Dialogue(self.index)
                d.lang = lang
                result = d.respond(q)
                self.assertIn(condition, result)
                self.assertNotIn("Редакция.", result)
                self.assertEqual(result.split(), d.last.full.split())
                for _ in range(3):
                    d.respond("следующий")
                self.assertIn(expected, d.source)
                self.assertNotRegex(d.source, r"пункт 2|2-тармақ")
                d.respond(normal)
                self.assertEqual(d.last.args, ("10", "2", ""))

    def test_expansion_does_not_verify_a_fictitious_point(self):
        for lang, q, expansion in [
            ("ru", "статья 9-2", "Прочитайте всю статью включая второй пункт"),
            ("kk", "9-2-бап", "Бапты толық екінші тармағымен қоса оқыңызшы"),
        ]:
            d = Dialogue(self.index)
            d.lang = lang
            d.respond(q)
            text = d.respond(expansion)
            self.assertNotEqual(d.action, "full", text)
            self.assertFalse(d.last.source)
