"""Bilingual scope, citation, compound requests and deictic district references."""

import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, demo

ROOT = Path(__file__).resolve().parents[1]


class References(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.db = Path(tmp.name)
        cls.index = Index(Store(cls.db / "demo.db"), new=demo(ROOT))

    def changed(self, article, point, rewrite):
        data = demo(ROOT)
        for m in data["materials"]:
            if m["type"] == "law":
                row = next(
                    r
                    for r in m["rows"]
                    if (r["article"], r["point"]) == (article, point)
                )
                rewrite(row, m["lang"])
        return Index(Store(self.db / f"{self._testMethodName}.db"), new=data)

    def test_possessive_does_not_consume_following_clause(self):
        for lang, q in [
            ("ru", "Укажите кандидатов нашего округа, назовите весь список."),
            ("ru", "Кандидаты моего избирательного округа, кого зарегистрировали?"),
            (
                "ru",
                "В нашем округе всех кандидатов уже зарегистрировали? Назови список.",
            ),
            ("kk", "Біздің округте кімдер кандидат болып тіркелді?"),
            ("kk", "Солтүстік округтен ұсынылған кандидаттар кімдер?"),
        ]:
            with self.subTest(q=q):
                a = self.index.answer(q, lang=lang, demo=True)
                self.assertEqual(a.kind, "candidates")
                self.assertEqual(
                    a.text.splitlines()[1:], ["Алина Сказочная", "Данияр Облачный"]
                )
                self.assertIn("1, 2", a.source)

    def test_contradictory_area_or_election_blocks_roster(self):
        for lang, q in [
            ("ru", "Назови кандидатов нашего округа Юг"),
            ("ru", "Назови кандидатов округа Север и округа Юг"),
            ("ru", "Список кандидатов нашего округа номер 17"),
            ("ru", "В нашем округе кто участвует в областных выборах?"),
            ("kk", "Оңтүстік округте тіркелген кандидаттарды атаңызшы"),
            ("kk", "Шығыс округтен ұсынылған кандидаттар кімдер?"),
            ("kk", "Біздің округтегі қалалық мәслихатқа кандидаттар кімдер?"),
        ]:
            with self.subTest(q=q):
                a = self.index.answer(q, lang=lang, demo=True, tool="list_candidates")
                self.assertFalse(a.source or a.campaign)
                self.assertNotIn("Облачный", a.text)

    def test_cleaning_location_never_uses_default_with_exception(self):
        for lang, q, expect in [
            (
                "ru",
                "При уборке куда ставят модель здания?",
                "Во время уборки макет хранится в шкафу.",
            ),
            (
                "ru",
                "Пока проходит уборка, где тактильный макет?",
                "Во время уборки макет хранится в шкафу.",
            ),
            (
                "kk",
                "Ғимараттың макетін тазалық уақытында қайда апарады?",
                "Тазалық кезінде макет шкафта сақталады.",
            ),
            (
                "kk",
                "Тазалау кезінде тактильді макетті қайда қояды?",
                "Тазалық кезінде макет шкафта сақталады.",
            ),
        ]:
            with self.subTest(q=q):
                a = self.index.answer(q, lang=lang, demo=True)
                self.assertEqual(a.text, "2. " + expect)
                self.assertEqual(a.args, ("3", "2", ""))
                self.assertEqual(len(a.keys), 1)
                self.assertIn("пункт 2" if lang == "ru" else "2-тармақ", a.source)
                other = self.index.answer(
                    "", prior=a, lang="ru" if lang == "kk" else "kk", demo=True
                )
                self.assertEqual(other.keys, a.keys)
                self.assertIn("шкаф", other.text)

    def test_missing_condition_is_not_guessed(self):
        ix = self.changed("3", "2", lambda row, lang: row.update(note="1"))
        for lang, q in [
            ("ru", "Где находится макет при уборке?"),
            ("kk", "Тазалық кезінде макет қай жерде?"),
        ]:
            with self.subTest(q=q):
                self.assertFalse(ix.answer(q, lang=lang, demo=True).source)

    def test_relocated_item_comes_from_changed_row(self):
        def move(row, lang):
            row["text"] = (
                row["text"]
                .replace("в шкафу", "в кладовой")
                .replace("шкафта", "қоймада")
            )

        ix = self.changed("3", "2", move)
        for lang, q, location in [
            ("ru", "Где макет во время уборки?", "в кладовой"),
            ("kk", "Тазалық кезінде макет қайда сақталады?", "қоймада"),
        ]:
            a = ix.answer(q, lang=lang, demo=True)
            self.assertIn(location, a.text)
            self.assertNotIn("шкаф", a.text)

    def test_different_time_or_subject_has_no_support(self):
        for lang, q in [
            ("ru", "Когда идёт уборка макета?"),
            ("ru", "Где находится макет после уборки?"),
            ("ru", "Где макет до уборки?"),
            ("ru", "Куда ставят макет аэропорта во время уборки?"),
            ("kk", "Макетті тазалау қашан өтеді?"),
            ("kk", "Тазалық аяқталған соң макет қайда?"),
            ("kk", "Тазалық кезінде картаны қайда қояды?"),
        ]:
            with self.subTest(q=q):
                self.assertFalse(self.index.answer(q, lang=lang, demo=True).source)

    def test_inflected_references_preserve_selection(self):
        for lang, q in [
            ("ru", "В первой статье второй пункт"),
            ("ru", "Пункт два статьи один"),
            ("kk", "Жадынаманың бірінші бабындағы екінші тармақ не дейді?"),
            ("kk", "1-бабының 2-тармағын оқыңызшы"),
        ]:
            with self.subTest(q=q):
                a = self.index.answer(q, lang=lang, demo=True)
                self.assertEqual(a.args, ("1", "2", ""))
                self.assertEqual(len(a.keys), 4)
        q = "Құжаттың бірінші бабындағы екінші тармақтың екінші тармақшасын оқыңыз"
        a = self.index.answer(q, lang="kk", demo=True)
        self.assertEqual(a.args, ("1", "2", "2"))
        self.assertEqual(
            a.text, "2. Тіреудің үстінде мыналар бар:\n2) үлкейткіш әйнек;"
        )
        self.assertIn("2-тармақша", a.source)
        for q in (
            "Құжаттың 1-бабындағы тармақ",
            "1-бабындағы 9-тармақ",
            "Откройте пункт статьи 1",
        ):
            self.assertFalse(self.index.answer(q, lang="kk", demo=True).source)

    def test_combined_amenities_require_both_facts(self):
        def remove_seats(row, lang):
            row["text"] = (
                row["text"].replace("кресла и ", "").replace("креслолар мен ", "")
            )

        missing = self.changed("4", "1", remove_seats)
        for lang, q in [
            ("ru", "Можно немного посидеть и выпить воды?"),
            ("kk", "Біраз су ішіп, отыруға бола ма?"),
            ("kk", "Демалыс бөлмесінде су ішіп, отыруға бола ма?"),
        ]:
            with self.subTest(q=q):
                a = self.index.answer(q, lang=lang, demo=True)
                self.assertEqual(a.args, ("4", "1", ""))
                self.assertIn("кресл", a.text)
                self.assertIn("вода" if lang == "ru" else "ауызсу", a.text)
                self.assertFalse(missing.answer(q, lang=lang, demo=True).source)
