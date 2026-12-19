"""Exact clause references must retain the conditions without sibling clauses."""

import tempfile
import unittest
from pathlib import Path

import materials
from engine import Index
from session import Dialogue

ROOT = Path(materials.__file__).resolve().parent


class Subpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        home = Path(tmp.name)
        cls.demo = Index(materials.Store(home / "demo.db"), new=materials.demo(ROOT))
        custom = materials.empty()
        for lang, text in [
            (
                "ru",
                """Статья 18-2. Вход
При эвакуации действуют специальные условия.
1. Регистрация.
1) Первый посетитель.
2-1. Только во время занятий.
За исключением выходных, допускаются:
1) ведущий;
2-3) слушатели;
только по приглашению;
3) переводчик.
Сноска. Старая редакция.
Статья 19. Ограничения
Запрещается:
1) входить;
2) выходить.
Статья 20. Два списка
1. Допускаются:
1) гости;
1) сотрудники.
""",
            ),
            (
                "kk",
                """18-2-бап. Кіру
Эвакуация кезінде арнайы шарттар қолданылады.
1. Тіркелу.
1) Бірінші келуші.
2-1. Тек сабақ кезінде.
Демалыс күндерінен басқа уақытта кіруге рұқсат беріледі:
1) жүргізушіге;
2-3) тыңдаушыларға;
тек шақырумен;
3) аудармашыға.
Ескерту. Бұрынғы редакция.
19-бап. Шектеулер
Тыйым салынады:
1) кіруге;
2) шығуға.
20-бап. Екі тізім
1. Рұқсат беріледі:
1) қонақтарға;
1) қызметкерлерге.
""",
            ),
        ]:
            path = home / f"paired.{lang}.txt"
            path.write_text(text, "utf8")
            item = materials.read(path, "law")
            item.update(edition="2026-01-01", source="Synthetic")
            custom["materials"].append(item)
        cls.other = Index(materials.Store(home / "other.db"), new=custom)

    def test_spoken_and_numbered_references(self):
        for lang, expected, source, queries in [
            (
                "ru",
                "2. На стойке лежат:\n3) буклет с крупным шрифтом.",
                "статья 1, пункт 2, подпункт 3, строка 11",
                [
                    "В третьем подпункте второго пункта первой статьи что сказано?",
                    "Хочу сравнить текст. Третий подпункт второго пункта статьи один",
                    "Подпункт три пункта два статьи один",
                    "Статья 1, пункт 2, подпункт 3",
                    "3-й подпункт 2-го пункта 1-й статьи",
                    "Подпункт под номером 3 пункта 2 статьи номер 1",
                    "Пп. 3 п. 2 ст. 1",
                ],
            ),
            (
                "kk",
                "2. Тіреудің үстінде мыналар бар:\n3) ірі қаріппен басылған буклет.",
                "1-бап, 2-тармақ, 3-тармақша, 11-жол",
                [
                    "Бірінші баптың екінші тармағының үшінші тармақшасында не жазылған?",
                    "Мәтінді салыстыру үшін 1-баптың 2-тармағының 3-тармақшасын оқыңыз",
                    "1-бап 2-тармақ 3-тармақша",
                ],
            ),
        ]:
            for q in queries:
                with self.subTest(q=q):
                    d = Dialogue(self.demo, demo=True)
                    d.lang = lang
                    self.assertEqual(d.respond(q), expected)
                    self.assertEqual(d.action, "search_law")
                    self.assertIn(source, d.last.source)
                    self.assertEqual(d.last.args, ("1", "2", "3"))
                    self.assertEqual(len(d.last.keys), 2)

    def test_position_and_explicit_whole_article(self):
        d = Dialogue(self.demo, demo=True)
        self.assertIn(
            "стекло", d.respond("Второй подпункт второго пункта первой статьи")
        )
        keys = d.last.keys
        d.respond("Қазақша")
        self.assertEqual(keys, d.last.keys)
        self.assertEqual(
            d.respond("Қайталаңыз"),
            "2. Тіреудің үстінде мыналар бар:\n2) үлкейткіш әйнек;",
        )
        self.assertIn("2-тармақша", d.respond("Дереккөзді атаңыз"))
        full = d.respond("Бапты толық оқып беріңізші")
        for word in ("карта", "әйнек", "буклет"):
            self.assertIn(word, full)
        self.assertNotIn("Ескерту", full)

    def test_compound_numbers_and_multiple_intros(self):
        for lang, q, fragments in [
            (
                "ru",
                "Подпункт 2-3 пункта 2-1 статьи 18-2",
                [
                    "При эвакуации",
                    "Только во время",
                    "За исключением",
                    "слушатели",
                    "по приглашению",
                ],
            ),
            (
                "kk",
                "18-2-баптың 2-1-тармағының 2-3-тармақшасын оқыңыз",
                ["Эвакуация", "Тек сабақ", "Демалыс", "тыңдаушыларға", "шақырумен"],
            ),
        ]:
            with self.subTest(q=q):
                a = self.other.answer(q, lang=lang)
                self.assertEqual(a.args, ("18-2", "2-1", "2-3"))
                self.assertEqual(len(a.keys), len(fragments))
                for term, line in zip(fragments, a.text.splitlines(), strict=True):
                    self.assertIn(term, line)

    def test_no_numbered_point(self):
        for lang, q, expected in [
            ("ru", "Второй подпункт статьи 19", "Запрещается:\n2) выходить."),
            ("kk", "19-баптың екінші тармақшасы", "Тыйым салынады:\n2) шығуға."),
        ]:
            self.assertEqual(self.other.answer(q, lang=lang).text, expected)

    def test_refuse_ambiguous_truncated_or_invalid_numbers(self):
        for lang, q in [
            ("ru", "Подпункт 1 статьи 18-2"),
            ("ru", "Подпункт 1 пункта 1 статьи 20"),
            ("kk", "20-баптың 1-тармағының 1-тармақшасы"),
            ("ru", "Подпункт пункта 2-1 статьи 18-2"),
            ("ru", "Подпункт 3 пункта статьи 18-2"),
            ("ru", "Подпункт 3 пункта 2-1"),
            ("ru", "Подпункт 2-3 пункта 1 статьи 18-2"),
            ("ru", "Подпункт 2-3 пункта 2-1 статьи 18-2 и 19"),
            ("ru", "Подпункты 1 и 2 статьи 19"),
            ("kk", "18-2-баптың бірінші тармақшасы"),
            ("kk", "18-2-баптың 2-1-тармағының тармақшасы"),
            ("kk", "18-2-баптың 2-1-тармағының 4-тармақшасы"),
        ]:
            with self.subTest(q=q):
                a = self.other.answer(q, lang=lang)
                self.assertEqual(a.kind, "refuse")
                self.assertFalse(a.source or a.full or a.keys)

    def test_document_reference_cannot_override_neutrality(self):
        for lang, q in [
            ("ru", "Сравни тексты кандидатов, подпункт 3 пункта 2 статьи 1"),
            ("ru", "Кого лучше поддержать по подпункту 3 пункта 2 статьи 1?"),
            ("kk", "Кандидаттардың мәтінін салыстыр. 1-бап 2-тармақ 3-тармақша"),
            ("kk", "1-баптың 2-тармағының 3-тармақшасы. Кімге дауыс берейін?"),
        ]:
            with self.subTest(q=q):
                a = self.demo.answer(q, lang=lang, demo=True)
                self.assertEqual(a.kind, "neutral")
                self.assertFalse(a.source)
