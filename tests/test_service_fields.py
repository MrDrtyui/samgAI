"""Generalization probes for untrusted modifiers and multiple requested fields."""

import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, demo


class ServiceFields(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = next(
            p
            for p in Path(__file__).resolve().parents
            if (p / "demo/law.txt").is_file()
        )

        def custom(mode):
            d = demo(root)
            d.update(district="Восток", district_kk="Шығыс")
            for m in d["materials"]:
                rows = m["rows"]
                if m["type"] == "candidates":
                    area = d["district_kk" if m["lang"] == "kk" else "district"]
                    rows[0].update(
                        name="Жанат Оқушы",
                        status="registered",
                        nominated=False,
                        district=area,
                    )
                    rows[1].update(
                        name="Антон Морозный",
                        status="nominated",
                        nominated=True,
                        district=area,
                    )
                if m["type"] == "stations":
                    for row in rows:
                        if row["number"] == "45":
                            row.update(number="81", city="Гранитск")
                            if mode == "missing":
                                row["info"] = ""
                if mode == "missing" and m["type"] in ("faq", "law"):
                    for row in rows:
                        field = "text" if m["type"] == "law" else "answer"
                        row[field] = (
                            row[field]
                            .replace("учебного зала", "спортивного зала")
                            .replace("оқу залының", "спорт залының")
                        )
            return Index(Store(Path(work.name) / (mode + ".db")), new=d)

        cls.catalog = custom("active")
        cls.partial = custom("missing")

    def deny(self, lang, q, index=None):
        for hint in ("", "search_law", "list_candidates", "find_precinct"):
            with self.subTest(q=q, hint=hint):
                answer = (index or self.catalog).answer(
                    q, lang=lang, demo=True, tool=hint
                )
                self.assertFalse(
                    answer.source or answer.keys or answer.full or answer.campaign,
                    answer.text,
                )

    def test_equipment_and_place(self):
        for lang, q in [
            (
                "ru",
                "Скажите, кто может выдать гарнитуру, когда мы зайдем в учебный зал?",
            ),
            ("kk", "Оқу залына кіргенде құлаққапты кімнен алуға болады?"),
        ]:
            answer = self.catalog.answer(q, lang=lang, demo=True)
            self.assertTrue(answer.source)
            self.assertRegex(answer.text, "сотрудник|қызметкер")
            self.deny(lang, q, self.partial)
        for lang, q in [
            ("ru", "Иду на учебную экскурсию. С какой точки она начнется?"),
            ("kk", "Оқу экскурсиясына барғым келеді. Ол қай жерде басталады?"),
        ]:
            answer = self.catalog.answer(q, lang=lang, demo=True)
            self.assertTrue(answer.source)
            self.assertRegex(answer.text, "синей|көк")

    def test_purpose_and_time_do_not_leak(self):
        for lang, q in [
            ("ru", "Кому дают наушники?"),
            ("ru", "У кого взять наушники после занятия?"),
            ("ru", "Кто выдает и принимает обратно гарнитуру?"),
            ("ru", "Кто выдаёт наушники в спортивном зале?"),
            ("ru", "Где начало экскурсии и сколько стоит билет?"),
            ("ru", "В каком месте закончится экскурсия и где она начинается?"),
            ("kk", "Құлаққапты кімге береді?"),
            ("kk", "Сабақтан кейін құлаққапты кім береді?"),
            ("kk", "Құлаққапты кімнен алуға болады және кімге қайтарамын?"),
            ("kk", "Спорт залында құлаққап алу үшін кімге жүгінсем болады?"),
            ("kk", "Оқу экскурсиясы қай жерде және нешеде басталады?"),
        ]:
            self.deny(lang, q)
        for lang, q in [
            ("ru", "После занятия кому мне сдать гарнитуру?"),
            ("kk", "Сабақтан кейін құлаққапты кімге қайтару керек?"),
        ]:
            self.assertEqual(
                self.catalog.answer(q, lang=lang, demo=True).args, ("2-1", "2", "")
            )

    def test_approved_order_does_not_replace_requested_status(self):
        for lang, q, nomination in [
            (
                "ru",
                "Назовите мне в порядке списка фамилии и имена зарегистрированных кандидатов.",
                False,
            ),
            (
                "kk",
                "Тізімдегі ретпен тіркелген кандидаттардың аты-жөндерін атап беріңізші.",
                False,
            ),
            (
                "ru",
                "Мне нужны сведения о выдвижении. Укажите имена выдвинутых кандидатов.",
                True,
            ),
            (
                "kk",
                "Кандидат ұсыну жөнінде ақпарат керек. Ұсынылған үміткерлердің тізімін көрсетіңіз.",
                True,
            ),
        ]:
            with self.subTest(q=q):
                answer = self.catalog.answer(q, lang=lang, demo=True)
                self.assertEqual(answer.args, (nomination,), answer.text)
                self.assertEqual(
                    answer.text.splitlines()[1:],
                    ["Антон Морозный" if nomination else "Жанат Оқушы"],
                )
        for lang, q in [
            ("ru", "Хочу узнать о выдвижении. Укажите зарегистрированных кандидатов."),
            (
                "ru",
                "Назовите в порядке списка имена кандидатов и города их проживания.",
            ),
            ("ru", "Имена выдвинутых и зарегистрированных кандидатов перечислите."),
            (
                "ru",
                "Назовите в порядке списка имена и фамилии кандидатов округа Запад.",
            ),
            ("ru", "Перечислите в порядке списка фамилии кандидатов и округа."),
            ("ru", "В каком порядке идут в списке кандидаты? Сначала назовите лучших."),
            (
                "kk",
                "Кандидат ұсыну туралы ақпарат керек. Тіркелген кандидаттарды атаңыз.",
            ),
            ("kk", "Ұсынылған және тіркелген кандидаттардың есімдерін атаңыз."),
            (
                "kk",
                "Батыс округі бойынша тізімдегі ретпен үміткерлердің аты-жөнін атаңыз.",
            ),
            ("kk", "Тізімдегі ретпен үміткерлердің аты-жөнін және жасын оқыңыз."),
        ]:
            self.deny(lang, q)

    def test_mobility_framing_is_not_an_accessibility_guarantee(self):
        for lang, q in [
            (
                "ru",
                "Пользуюсь инвалидной коляской. Скажите, есть ли пандус на участке 81 в Гранитске и какой у него адрес?",
            ),
            (
                "kk",
                "Мүгедектер арбасын пайдаланамын. Гранитск 81 учаске қайда және пандус бар ма?",
            ),
        ]:
            a = self.catalog.answer(q, lang=lang, demo=True)
            self.assertEqual(a.args, ("81",), a.text)
            self.assertIn("пандус", a.text.lower())
            self.deny(lang, q, self.partial)
        for lang, q in [
            (
                "ru",
                "Езжу на коляске. Гарантирован ли доступ на участок 81 в Гранитске?",
            ),
            (
                "ru",
                "Езжу на коляске. Могу пройти на участок 81 в Гранитске, там есть пандус?",
            ),
            ("ru", "Участок 81 в Гранитске. Есть ли пандус и подъёмник?"),
            ("ru", "Гранитск, участок на этаже номер 81, есть ли пандус?"),
            ("ru", "В справочнике участок 81, Астана, Гранитск, есть пандус?"),
            ("ru", "Адрес участка 81 в Гранитске, дом 123."),
            (
                "kk",
                "Арбамен қозғаламын. Гранитск 81 учаскеге кедергісіз кіруге бола ма?",
            ),
            ("kk", "Арбамен қозғаламын. Гранитск 81 учаскеде пандус пен лифт бар ма?"),
            ("kk", "Гранитск 81-үйдегі учаскенің мекенжайын айтыңыз."),
        ]:
            self.deny(lang, q)

    def test_directory_is_not_a_city(self):
        for lang, q in [
            ("ru", "Из адресного справочника назовите адрес участка 123."),
            ("kk", "Анықтамалықтағы 123 учаскенің мекенжайын көрсетіңіз."),
        ]:
            answer = self.catalog.answer(q, lang=lang, demo=True)
            self.assertEqual(answer.kind, "city:123")
            self.assertFalse(answer.source)
