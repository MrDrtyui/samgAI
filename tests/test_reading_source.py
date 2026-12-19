"""F2, F6 and F7 must refer to the active document and passage."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import Index
from materials import Store, demo, empty, read
from session import Dialogue

ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "demo/law.txt").is_file()
)
F2 = "повтори"
F6 = "назови источник"
F7 = "прочитай полностью"
POINT = {
    "ru": "В памятке есть третья статья. Прочитайте мне её первый пункт.",
    "kk": "Жадынамада үшінші бап бар. Сол баптың бірінші тармағын оқыңызшы.",
}
EXPAND = {
    "ru": "Прочитайте всю статью, включая второй пункт.",
    "kk": "Бапты толық екінші тармағымен қоса оқыңызшы",
}


class ReadingSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        home = Path(folder.name)
        cls.index = Index(Store(home / "demo.db"), new=demo(ROOT))
        data = empty()
        for lang, text in [
            (
                "ru",
                """Глава 4. Зал
Статья 5-2. Правила
1. Войдите. Подождите.
Сноска. Архив.
2-1. Возьмите:
1) карту;
2) буклет.
Статья 6. Отдых
1. Кресла в холле.""",
            ),
            (
                "kk",
                """Жинақ

4-тарау. Зал
5-2-бап. Тәртіп
1. Кіріп күтіңіз.
Ескерту. Мұрағат.

2-1. Алыңыз:
1) картаны;
2) кітапшаны.
6-бап. Демалыс
1. Креслолар дәлізде.""",
            ),
        ]:
            path = home / f"manual.{lang}.txt"
            path.write_text(text, "utf8")
            item = read(path, "law")
            item.update(
                source="Test " + lang,
                edition="2026-04-03",
                start="2026-05-01",
                end="2030-08-31",
            )
            data["materials"].append(item)
        cls.extra = Index(Store(home / "manual.db"), new=data)

    def demo_start(self, lang):
        d = Dialogue(self.index, True)
        d.lang = lang
        d.respond(POINT[lang])
        self.assertEqual(d.last.args, ("3", "1", ""))
        return d

    def assert_cite(self, d, expected):
        before = (d.pos, d.item, d.whole, d.last)
        self.assertIn(expected, d.source)
        self.assertEqual(d.respond(F6), d.source)
        self.assertEqual(d.action, "read_source")
        self.assertEqual(before, (d.pos, d.item, d.whole, d.last))

    def test_full_keeps_partial_anchor_in_both_languages(self):
        for lang, target, partial, whole, direct in [
            (
                "ru",
                "kk",
                "пункт 1, строка 19",
                "3-бап толық, 18–20-жолдар",
                "3-баптың 2-тармағы",
            ),
            (
                "kk",
                "ru",
                "1-тармақ, 19-жол",
                "статья 3 полностью, строки 18–20",
                "Пункт 2 статьи 3",
            ),
        ]:
            for command in (F7, EXPAND[lang]):
                for keyboard in (True, False):
                    with self.subTest(lang=lang, command=command, keyboard=keyboard):
                        d = self.demo_start(lang)
                        anchor = d.last
                        self.assert_cite(d, partial)
                        self.assertEqual(d.respond(F2).split(), anchor.text.split())
                        self.assertEqual(
                            d.respond(command).split(), anchor.full.split()
                        )
                        self.assertEqual(d.last, anchor)
                        self.assertNotIn(partial, d.respond(F6))
                        if keyboard:
                            d.switch(target)
                        else:
                            d.respond("Қазақша" if target == "kk" else "Русский")
                        self.assertEqual(d.lang, target)
                        self.assert_cite(d, whole)
                        self.assertEqual(d.respond(F2).split(), d.last.full.split())
                        self.assert_cite(d, whole)
                        self.assertEqual(d.respond(F7).split(), d.last.full.split())
                        self.assert_cite(d, whole)
                        d.respond(direct)
                        self.assert_cite(
                            d,
                            "2-тармақ, 20-жол"
                            if target == "kk"
                            else "пункт 2, строка 20",
                        )
                        self.assertEqual(d.respond(F2).split(), d.last.text.split())
                        self.assertFalse(d.whole)

    def test_explicit_article_and_navigating_subpoints(self):
        d = self.demo_start("ru")
        d.respond("Статья 1")
        self.assert_cite(d, "статья 1 полностью, строки 6–11")
        d.respond("Подпункт 2 пункта 2 статьи 1")
        self.assert_cite(d, "пункт 2, подпункт 2, строка 10")
        self.assertEqual(d.respond(F2).split(), d.last.text.split())
        self.assertNotIn("буклет", d.last.text)
        d.respond(F7)
        for _ in range(4):
            d.respond("Следующий")
        self.assertIn("стекло", d.respond(F2))
        self.assert_cite(d, "пункт 2, подпункт 2, строка 10")
        d.switch("kk")
        self.assert_cite(d, "2-тармақ, 2-тармақша, 10-жол")
        self.assertIn("әйнек", d.respond(F2))
        self.assertIn("буклет", d.respond("келесі"))
        self.assert_cite(d, "3-тармақша, 11-жол")
        d.respond(F7)
        self.assert_cite(d, "1-бап толық, 6–11-жолдар")
        d.respond("Тіркелген кандидаттар")
        self.assertEqual(d.last.kind, "candidates")
        self.assertEqual(d.respond(F6), d.last.source)
        d.respond("Екінші кандидат")
        self.assertIn("Облачный", d.respond(F2))
        self.assertEqual(d.respond(F7), d.last.text)
        self.assertEqual(d.respond(F6), d.last.source)

    def test_faq_expansion_uses_the_referenced_law_only(self):
        d = self.demo_start("ru")
        d.respond("Кто выдаёт наушники?")
        self.assertEqual(d.last.kind, "faq")
        self.assert_cite(d, "ответ 1")
        d.respond(F7)
        self.assertNotIn("ответ 1", d.respond(F6))
        self.assert_cite(d, "статья 2-1 полностью, строки 15–17")
        d.switch("kk")
        self.assert_cite(d, "2-1-бап толық, 15–17-жолдар")
        self.assertNotIn("жауап 1", d.respond(F6))

    def test_relayout_uses_row_keys_not_sentence_index_or_russian_lines(self):
        d = Dialogue(self.extra)
        d.lang = "ru"
        with patch.object(self.extra, "day", return_value="2030-08-31"):
            d.respond("Пункт 2-1 статьи 5-2")
            self.assert_cite(d, "пункт 2-1, строка 5")
            d.respond(F7)
            self.assert_cite(d, "строки 2–3, 5–7")
            self.assertNotIn("Архив", d.respond(F2))
            for _ in range(4):
                d.respond("следующий")
            self.assert_cite(d, "подпункт 1, строка 6")
            d.switch("kk")
            self.assertIn("картаны", d.respond(F2))
            self.assert_cite(d, "1-тармақша, 9-жол")
            d.respond(F7)
            self.assert_cite(d, "5-2-бап толық, 4–5, 8–10-жолдар")
            self.assertNotIn("Мұрағат", d.respond(F2))
            d.respond("келесі")
            self.assertIn("Кіріп", d.respond(F2))
            d.switch("ru")
            self.assert_cite(d, "пункт 1, строка 3")

    def test_expiration_and_inconsistent_expansion_drop_the_reference(self):
        for cmd in (F2, F6, F7, "Қазақша", "следующий", "продолжи"):
            with self.subTest(cmd=cmd):
                d = Dialogue(self.extra)
                d.lang = "ru"
                with patch.object(self.extra, "day", return_value="2030-08-31"):
                    d.respond("Пункт 1 статьи 5-2")
                    d.respond(F7)
                    self.assertTrue(d.source)
                with patch.object(self.extra, "day", return_value="2030-09-01"):
                    self.assertNotIn("Test", d.respond(cmd))
                    self.assertFalse(d.source or d.parts or d.whole)
        for change in ("edition", "note", "end", "approved"):
            with self.subTest(change=change):
                d = self.demo_start("ru")
                d.respond(F7)
                target = next(
                    m
                    for m in self.index.d["materials"]
                    if m["lang"] == "kk" and m["type"] == "law"
                )
                row = next(
                    r
                    for r in target["rows"]
                    if r["article"] == "3" and r["point"] == "2"
                )
                with (
                    patch.dict(row, {"note": "1"})
                    if change == "note"
                    else patch.dict(
                        target,
                        {change: False if change == "approved" else "2028-01-01"},
                    )
                ):
                    d.switch("kk")
                    self.assertFalse(d.source or d.parts or d.whole)
                    self.assertNotIn("Макет", d.respond(F2))
