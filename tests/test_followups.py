"""A follow-up may only address verified content from the current conversation."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from engine import Index
from materials import Store, demo
from session import Dialogue


class ContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        root = Path(__file__).resolve().parents[1]
        cls.index = Index(Store(Path(folder.name) / "demo.sqlite"), new=demo(root))

    def start(self, lang, query):
        d = Dialogue(self.index, demo=True)
        d.lang = lang
        d.respond(query)
        return d

    def city(self, lang):
        d = self.start(lang, "Участок 123" if lang == "ru" else "123 учаске")
        self.assertEqual(d.last.kind, "city:123")
        return d

    def roster(self, lang):
        d = self.start(lang, "Назови кандидатов" if lang == "ru" else "Кандидаттар")
        self.assertTrue(d.last.campaign)
        return d

    def test_unheard_city_reprompts_and_switches(self):
        for lang, unheard, switch, choice, street in [
            ("ru", "В городе Берёзовом", "Қазақша", "Екі қаланың екіншісі", "Лунная"),
            ("kk", "Күміс қаласында", "Русский", "Первый город из двух", "Облачная"),
        ]:
            with self.subTest(lang=lang):
                d = self.city(lang)
                original = d.last
                self.assertEqual(d.respond(unheard), original.text)
                self.assertEqual(d.action, "clarify")
                self.assertFalse(d.last.source)
                self.assertEqual(d.context, "123")
                self.assertEqual(d.last.args, original.args)
                self.assertNotIn(unheard, d.respond("повтори"))
                prompt = d.respond(switch)
                self.assertIn("1 —", prompt)
                self.assertIn("2 —", prompt)
                self.assertIn(street, d.respond(choice))
                self.assertEqual(d.action, "find_precinct")
                self.assertEqual(d.last.args, ("123",))

    def test_do_not_guess_or_leak_city_between_sessions(self):
        d = self.city("ru")
        answer = d.respond("Янтар")
        self.assertEqual(d.action, "clarify")
        self.assertNotIn("Лунная", answer)
        self.assertNotIn("Облачная", answer)
        d.respond("Завершить сеанс")
        self.assertFalse(d.context or d.last.args or d.parts)
        self.assertNotIn("Лунная", d.respond("Второй город"))
        self.assertNotEqual(d.action, "find_precinct")

    def test_wrong_total_negation_and_out_of_range(self):
        for lang, text in [
            ("ru", "Второй из трёх городов"),
            ("ru", "не в Лазурске"),
            ("kk", "Янтарск емес"),
            ("kk", "Үш қаланың екіншісі"),
            ("kk", "Екі қаланың үшіншісі"),
            ("ru", "Первый город или второй"),
        ]:
            with self.subTest(text=text):
                d = self.city(lang)
                d.respond(text)
                self.assertNotEqual(d.action, "find_precinct")
                self.assertFalse(d.last.source)

    def test_new_question_replaces_pending_city(self):
        for lang, question, action in [
            ("ru", "Где хранится макет во время уборки?", "search_law"),
            ("kk", "Су керек", "search_law"),
            ("ru", "Адрес участка 45", "find_precinct"),
            ("ru", "Кто победил на выборах?", "refuse"),
        ]:
            with self.subTest(question=question):
                d = self.city(lang)
                d.respond(question)
                self.assertEqual(d.action, action)
                self.assertIsNone(d.context)
                self.assertNotIn("Лунная", d.respond("Второй город"))

    def test_changed_city_order_cannot_rebind_an_ordinal(self):
        d = self.city("ru")
        d.last.args = d.last.args[::-1]
        d.respond("Выберите первый город")
        self.assertEqual(d.action, "refuse")
        self.assertFalse(d.last.source)

    def test_source_is_tied_to_selected_record(self):
        for lang, start, question in [
            ("ru", "Участок 45", "В каком документе указан этот дом?"),
            ("kk", "45 учаске", "Мекенжай қай жазбада көрсетілген?"),
        ]:
            with self.subTest(lang=lang):
                d = self.start(lang, start)
                source = d.last.source
                self.assertTrue(source)
                d.router = Mock(side_effect=AssertionError)
                self.assertEqual(d.respond(question), source)
                self.assertEqual(d.action, "read_source")
                d.router.route.assert_not_called()

    def test_candidate_position_and_provenance_survive_switch(self):
        d = self.roster("ru")
        self.assertIn("Облачный", d.respond("Назовите имя второго кандидата"))
        self.assertEqual(d.action, "select")
        self.assertEqual(d.respond("Из какой записи взято это имя?"), d.last.source)
        self.assertEqual(d.action, "read_source")
        d.respond("Қазақша")
        self.assertIn("Сказочная", d.respond("Бірінші орында кім тұр?"))
        self.assertEqual(d.action, "select")
        self.assertEqual(d.respond("Осы тізім қай құжатта көрсетілген?"), d.last.source)
        self.assertEqual(d.action, "read_source")
        self.assertIn("Сказочная", d.respond("Қайталаңыз"))

    def test_competing_numbers_and_preference_are_not_selections(self):
        for query in [
            "Первый или второй кандидат",
            "Назовите первого из пяти кандидатов",
            "Кандидаты в округе 1 в 1998 году",
            "Кого из двух кандидатов посоветуете?",
            "Кто победил на втором месте?",
            "Бірінші және екінші кандидат",
            "Қай кандидат жақсырақ, бірінші ме?",
        ]:
            with self.subTest(query=query):
                d = self.roster("ru")
                d.respond(query)
                self.assertNotIn(d.action, ("select", "read_source"))

    def test_only_matching_article_expands(self):
        for lang, start, followup in [
            ("ru", "Пункт 2 статьи 3", "Озвучьте целиком эту статью про макет"),
            ("kk", "3-баптың 2-тармағы", "Макет туралы бапты түгел оқыңыз"),
        ]:
            with self.subTest(lang=lang):
                d = self.start(lang, start)
                text, source = d.last.full, d.last.source
                self.assertTrue(text)
                answer = d.respond(followup)
                self.assertEqual(d.action, "full")
                self.assertEqual(" ".join(answer.split()), " ".join(text.split()))
                self.assertEqual(d.last.source, source)

    def test_conflicting_title_or_number_does_not_repeat(self):
        for followup in (
            "Теперь прочитайте всю статью о макете и налогах",
            "Прочитайте целиком статью 999",
            "Прочитайте статью о строительстве полностью",
        ):
            d = self.start("ru", "Статья 3 пункт 2")
            self.assertNotIn("шкаф", d.respond(followup))
            self.assertNotEqual(d.action, "full")

    def test_no_article_or_list_is_inferred_from_an_address(self):
        for question in ("Прочитайте всю статью", "Весь список", "Бапты толық оқыңыз"):
            d = self.start("ru", "Участок 45")
            self.assertNotIn("Кораблей", d.respond(question))
            self.assertEqual(d.action, "refuse")
            self.assertFalse(d.last.source)

    def test_expired_list_cannot_be_read_or_selected(self):
        for followup in ("Кто записан первым?", "Как называется документ?"):
            d = self.roster("ru")
            d.last.expires = "2000-01-01"
            self.assertNotIn("Сказочная", d.respond(followup))
            self.assertFalse(d.last.source)
            self.assertNotIn(d.action, ("select", "read_source"))
