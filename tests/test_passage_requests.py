"""Only bind explicit locators and attributes attested in the selected passage."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from engine import Index
from materials import Store, demo
from session import Dialogue

ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / "demo/law.txt").is_file()
)


class PassageRequests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.index = Index(Store(Path(tmp.name) / "passages.db"), new=demo(ROOT))

    def start(self, lang):
        d = Dialogue(self.index, True)
        d.lang = lang
        return d

    def test_collective_is_the_point_and_no_other(self):
        for lang, content in (
            ("ru", "Зачитайте пункт 2 статьи 1 со всеми его подпунктами"),
            ("kk", "1-баптың 2-тармағын барлық тармақшаларымен қоса оқыңыз"),
        ):
            d = self.start(lang)
            answer = d.respond(content)
            self.assertEqual(d.last.args, ("1", "2", ""))
            self.assertEqual(len(d.last.keys), 4)
            self.assertEqual(answer.split(), d.last.text.split())
            self.assertNotIn(d.last.full.splitlines()[1], answer)
            self.assertNotRegex(answer, "Сноска|Ескерту")

    def test_compound_and_collective_must_be_distinct(self):
        for lang, query, origin in (
            (
                "ru",
                "Найдите пункт 2 статьи 1 и зачитайте из него подпункт 3",
                "Из какого пункта и подпункта вы это зачитали?",
            ),
            (
                "kk",
                "1-баптың 2-тармағын тауып соның 3-тармақшасын оқыңыз",
                "Осыны қай баптан алдыңыз?",
            ),
        ):
            d = self.start(lang)
            d.respond(query)
            self.assertEqual(d.last.args, ("1", "2", "3"))
            self.assertIn("буклет", d.last.text)
            self.assertNotRegex(d.last.text, "карта|стекло|әйнек")
            self.assertEqual(d.respond(origin), d.last.source)
            self.assertEqual(d.action, "read_source")
            d.respond("прочитай полностью")
            deeper = (
                "Из какого подпункта вы это прочитали?"
                if lang == "ru"
                else "Мұны қай тармақшадан алдыңыз?"
            )
            d.respond(deeper)
            self.assertNotEqual(d.action, "read_source")
            self.assertFalse(d.source)

    def test_qualified_name_must_occur_in_the_requested_point(self):
        for lang, q, expected in (
            (
                "ru",
                "Прочтите пункт 1 статьи 3 про тактильный макет со всеми условиями",
                "кроме времени уборки",
            ),
            (
                "kk",
                "Тактильді макет туралы 3 деген баптың 1-тармағын ештеңені қалдырмай оқыңыз",
                "Тазалық уақытын қоспағанда",
            ),
        ):
            d = self.start(lang)
            self.assertIn(expected, d.respond(q))
            self.assertEqual(d.last.args, ("3", "1", ""))
            self.assertIn("19", d.source)
        self.assertIn("шкаф", self.start("ru").respond("Пункт 2 статьи 3"))

    def test_unchanged_scope_of_full_reading(self):
        for lang, start, expand in (
            (
                "ru",
                "Статья 3 пункт 1",
                "Давайте эту же статью целиком, включая пункт 2",
            ),
            (
                "kk",
                "Маған 3 деген баптың 1-тармағы керек. Соны оқыңыз",
                "Бапты 2-тармағын қоса толық оқыңыз",
            ),
        ):
            d = self.start(lang)
            d.respond(start)
            self.assertEqual(d.last.args, ("3", "1", ""))
            self.assertEqual(d.respond(expand).split(), d.last.full.split())
            self.assertEqual(d.action, "full")
            self.assertIn("18–20", d.source)

    def test_context_does_not_fill_missing_or_conflicting_numbers(self):
        for lang, queries in {
            "ru": (
                "Пункт 2 статьи 1 со всеми подпунктами кроме первого",
                "Пункт 1 статьи 1 со всеми подпунктами",
                "Статья 1 включая все подпункты",
                "Только подпункт 1 пункта 2 статьи 1 включая все подпункты",
                "Найдите пункт 2 статьи 1 и зачитайте из него подпункт",
                "Прочтите пункт 1 статьи 3 про учебный макет",
                "Пункт 2 статьи 3 про тактильный макет",
                "Не читайте эту же статью целиком",
                "Давайте всю статью включая пункт 5",
                "Из какой статьи о другом здании вы это прочитали?",
            ),
            "kk": (
                "1-баптағы 1-тармақты барлық тармақшасымен бірге оқыңыз",
                "1-бапты барлық тармақшаларымен қоса оқыңыз",
                "1-баптың 2-тармағының 1-тармақшасын барлық тармақшаларымен қоса оқыңыз",
                "1-баптың 2-тармағын тауып соның тармақшасын ғана оқыңыз",
                "Жарықты макет туралы 3-баптың 1-тармағын оқыңыз",
                "Тактильді макет туралы 3-баптың 2-тармағын оқыңыз",
                "Бапты 9-тармағын қоса толық оқыңыз",
                "Бапты 2-тармағын қоса толық оқымаңыз",
                "Мұны қай баптан оқыдыңыз және учаске қайда?",
            ),
        }.items():
            for q in queries:
                for proposal in ("full", "search_law", "read_source"):
                    with self.subTest(q=q, proposal=proposal):
                        d = self.start(lang)
                        d.respond(
                            "Статья 3 пункт 1" if lang == "ru" else "3-бап 1-тармақ"
                        )
                        d.router = SimpleNamespace(
                            route=lambda q, l, *_, proposal=proposal: SimpleNamespace(
                                question=q, lang=l, name=proposal, confidence=0.99
                            )
                        )
                        d.respond(q)
                        self.assertFalse(d.source)
                        self.assertNotIn(
                            d.action, ("full", "read_source", "search_law")
                        )
