"""A city and number do not validate the rest of an address request."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from engine import Index
from materials import Store, demo
from session import Dialogue


class NamedAddress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.work = Path(work.name)
        cls.root = next(
            p
            for p in Path(__file__).resolve().parents
            if (p / "demo/law.txt").is_file()
        )
        cls.index = Index(Store(cls.work / "address.db"), new=demo(cls.root))

    def dialogue(self, lang):
        forced = SimpleNamespace(
            route=lambda q, lang, *_: SimpleNamespace(
                question=q,
                lang=lang,
                name="find_precinct",
                confidence=1.0,
            )
        )
        d = Dialogue(self.index, demo=True, router=forced)
        d.lang = lang
        return d

    def check_refusal(self, d, q):
        text = d.respond(q)
        self.assertEqual(d.action, "refuse", text)
        self.assertFalse(d.last.source or d.last.keys)
        self.assertNotRegex(text, r"Лунная|Облачная|Кораблей")

    def test_competing_or_negated_places(self):
        for lang, q in [
            ("ru", "Участок 123 не в Янтарске"),
            ("ru", "Адрес участка 123 в Астане, не в Лазурске"),
            ("ru", "В Астане адрес участка 123 в Янтарске"),
            ("ru", "Адрес участка 45 в Лазурске, Алматы"),
            ("ru", "Адрес участка 45 в Лазурске и в Янтарске"),
            ("ru", "Янтарск или Лазурск, участок 123"),
            ("kk", "Янтарск емес, Алматыда 123 учаске қайда?"),
            ("kk", "Алматыда Лазурск қаласындағы 45 учаске қайда?"),
            ("kk", "Лазурскідегі 45 учаскенің мекенжайы Астанада"),
            ("kk", "Лазурск және Янтарск 123 учаске қайда?"),
        ]:
            with self.subTest(q=q):
                self.check_refusal(self.dialogue(lang), q)

    def test_staff_and_unconfirmed_attributes(self):
        for lang, q in [
            ("ru", "Какова фамилия директора участка 123 в Янтарске?"),
            ("ru", "Имя секретаря участка 45 Лазурск"),
            ("ru", "Адрес участка 45 в Лазурске и имя дежурного"),
            ("ru", "С какой стороны войти на участок 123 в Янтарске?"),
            ("ru", "Участок 123 в Лазурске, там есть кнопка вызова?"),
            ("kk", "Лазурск қаласындағы 123 учаскенің хатшысының аты"),
            ("kk", "Лазурск қаласындағы 45 учаскеде аудармашы бар ма?"),
            ("kk", "Янтарскідегі 123 учаскеге қай жақтан кіремін?"),
            ("kk", "Лазурск 45 учаскенің мекенжайы және жұмыс кестесі"),
        ]:
            with self.subTest(q=q):
                self.check_refusal(self.dialogue(lang), q)

    def test_after_clarification_and_switch(self):
        for lang, first, switch, choice, street, bad in [
            (
                "ru",
                "Адрес участка 123?",
                "Қазақша",
                "Янтарск қаласы",
                "Лунная",
                "А в Янтарске фамилия заведующего?",
            ),
            (
                "kk",
                "123 учаске қайда?",
                "Русский",
                "В городе Лазурске",
                "Облачная",
                "Ал Лазурск қаласында хатшының аты қандай?",
            ),
        ]:
            with self.subTest(lang=lang):
                d = self.dialogue(lang)
                d.respond(first)
                self.assertEqual(d.last.kind, "city:123")
                d.respond(switch)
                self.assertIn(street, d.respond(choice))
                prior = d.last
                d.switch(lang)
                self.assertEqual((d.last.pair, d.last.keys), (prior.pair, prior.keys))
                self.assertIn(street, d.last.text)
                self.assertTrue(d.last.source)
                self.check_refusal(d, bad)

    def test_confirmed_amenities_and_mixed_languages(self):
        for lang, q, expected in [
            ("ru", "В Янтарске на каком этаже участок 123?", "Первый этаж"),
            ("ru", "Можете подсказать, где 45-й участок в г. Лазурске?", "Кораблей"),
            ("ru", "В Лазурске как войти на участок 123?", "Вход со двора"),
            (
                "ru",
                "Адрес участка 45 в Лазурск қаласы. Там есть пандус?",
                "Есть пандус",
            ),
            ("kk", "Лазурск 123 учаскеге қай жақтан кіремін?", "Ауладан кіріңіз"),
            ("kk", "Янтарск қаласында 123 учаске қай қабатта?", "Бірінші қабат"),
            ("kk", "В Лазурске 45 учаскеде пандус бар ма?", "Пандус бар"),
            ("kk", "Кешіріңіз, Лазурск қаласындағы 45-учаске қайда?", "Кораблей"),
        ]:
            with self.subTest(q=q):
                d = self.dialogue(lang)
                self.assertIn(expected, d.respond(q))
                self.assertTrue(d.last.source)

    def test_imported_compound_name_and_configured_city(self):
        data = demo(self.root)
        for material in data["materials"]:
            if material["type"] == "stations":
                for row in material["rows"]:
                    if row["number"] == "45":
                        row["city"] = "Новый Маяк"
        data.update(number="45", city="Новый Маяк", city_kk="Новый Маяк")
        index = Index(Store(self.work / "custom.db"), new=data)
        for lang, q in [
            ("ru", "Адрес участка 45, Новый Маяк"),
            ("kk", "Новый Маяк қаласындағы 45 учаске қайда?"),
        ]:
            with self.subTest(q=q):
                self.assertIn("Кораблей", index.answer(q, lang=lang, demo=True).text)
        for lang, q in [
            ("ru", "Адрес участка 45, Северный Новый Маяк"),
            ("ru", "Какое расписание у участка?"),
            ("kk", "Новый Маяк 45 учаске Алматыда"),
            ("kk", "Учаскеде кезекші бар ма?"),
        ]:
            with self.subTest(q=q):
                self.assertFalse(index.answer(q, lang=lang, demo=True).source)
