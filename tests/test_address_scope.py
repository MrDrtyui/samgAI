import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, demo


class SingleAddress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.catalog = Index(
            Store(Path(temp.name) / "address.sqlite"),
            new=demo(Path(__file__).resolve().parents[1]),
        )

    def test_area_cannot_be_dropped_for_unique_number(self):
        for lang, query in [
            ("ru", "Речной участок под номером сорок пять"),
            ("ru", "Адрес участка сорок пять горное село"),
            ("ru", "Ищу участок сорок пять в Янтарске"),
            ("ru", "где находится участок сорок пять он апрель"),
            ("kk", "Қызылтау қырық бесінші учаскенің мекенжайы қандай"),
            ("kk", "қырық бесінші учаске қайда қара көл"),
        ]:
            with self.subTest(query=query):
                a = self.catalog.answer(
                    query, lang=lang, demo=True, tool="find_precinct"
                )
                self.assertFalse(a.source)
                self.assertNotIn("Кораблей", a.text)

    def test_supported_address_and_followup(self):
        for lang, query, context in [
            ("ru", "Подскажите, как пройти к участку под номером сорок пять", None),
            ("ru", "Сорок пять", True),
            ("ru", "Где расположен участок 45 в Лазурске?", None),
            ("kk", "Қырық бесінші учаске қай жерде орналасқан?", None),
            ("kk", "Қырық бес", True),
            ("kk", "Лазурск қаласындағы қырық бесінші учаскенің мекенжайы", None),
        ]:
            with self.subTest(query=query):
                a = self.catalog.answer(query, lang=lang, demo=True, context=context)
                self.assertEqual(a.kind, "station", a.text)
                self.assertIn("Кораблей", a.text)
