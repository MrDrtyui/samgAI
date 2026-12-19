"""Cross-turn references and competing facts must survive normalization."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from engine import Index
from materials import Store, demo
from session import Dialogue


class SpokenContext(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.db = Index(Store(Path(tmp.name) / "index.db"), new=demo(Path(__file__).resolve().parents[1]))

    def dialog(self, language, initial=None):
        d = Dialogue(self.db, demo=True)
        d.lang = language
        if initial:
            d.respond(initial)
        return d

    def test_prior_point_then_article_including_an_existing_point(self):
        for language, initial, follow, expected in [
            ("ru", "В памятке есть третья статья. Прочитайте мне её первый пункт.",
             "Озвучьте всю статью, включая второй пункт", "в шкафу"),
            ("kk", "Жадынамада үшінші бап бар. Сол баптың бірінші тармағын оқыңызшы.",
             "Бапты толық екінші тармағымен қоса оқыңызшы", "шкафта"),
        ]:
            with self.subTest(language=language):
                d = self.dialog(language, initial)
                old = d.last
                self.assertEqual(old.args, ("3", "1", ""))
                self.assertNotIn(expected, old.text)
                response = d.respond(follow)
                self.assertEqual(response.split(), old.full.split())
                self.assertIn(expected, response)
                self.assertEqual(d.action, "full")
                self.assertTrue(d.whole)

    def test_no_implicit_change_of_article_or_document(self):
        for language, command in [
            ("ru", "Прочитайте всю статью, включая шестой пункт"),
            ("ru", "Не прочитывайте всю статью с первым пунктом"),
            ("ru", "Прочитайте статью целиком, включая первый и второй пункты закона"),
            ("ru", "Откройте статью 3 из памятки номер 10"),
            ("ru", "Прочитайте статью 3 из другого закона"),
            ("ru", "Статья 3. Какие кандидаты зарегистрированы?"),
            ("kk", "Бапты толық бесінші тармағымен қоса оқыңызшы"),
            ("kk", "Бапты толық екінші тармағымен қоса оқымаңыз"),
            ("kk", "Үшінші бап бар. Төртінші баптың бірінші тармағын оқыңыз."),
            ("kk", "3-бап. Қандай кандидаттар тіркелген?"),
        ]:
            with self.subTest(command=command):
                d = self.dialog(language, "Статья 3 пункт 1" if language == "ru" else "3-баптың 1-тармағы")
                previous = d.last
                self.assertTrue(previous.full)
                answer = d.respond(command)
                self.assertNotIn(previous.text, answer)
                self.assertFalse(d.last.source)
                self.assertNotIn(d.action, ("full", "repeat", "read_source"))

    def test_model_cannot_misattribute_an_unrelated_topic(self):
        for language, initial, valid, unrelated in [
            ("ru", "Статья 3 пункт 1", "Откуда эта информация про макет?", "Откуда эта информация про планету?"),
            ("kk", "3-баптың 1-тармағы", "Макет туралы ақпарат қайдан алынды?", "Мектеп туралы ақпарат қайдан алынды?"),
        ]:
            with self.subTest(language=language):
                d = self.dialog(language, initial)
                prior = d.last
                self.assertTrue(prior.source)
                d.router = SimpleNamespace(route=lambda q, lang, *_: SimpleNamespace(
                    name="read_source", confidence=1.0, question=q, lang=lang))
                self.assertEqual(d.respond(valid), prior.source)
                self.assertNotEqual(d.respond(unrelated), prior.source)
                self.assertNotEqual(d.action, "read_source")

    def test_city_binding_switch_and_repeat(self):
        for lang, initial, choose, repeat, street in [
            ("ru", "Где находится участок 123?", "Я живу в городе Лазурске",
             "Я не расслышала конец, повторите адрес", "Облачная"),
            ("kk", "123 учаске қайда?", "Мен Янтарск қаласында тұрамын",
             "Соңын естімей қалдым, мекенжайды қайталаңызшы", "Лунная"),
        ]:
            with self.subTest(lang=lang):
                d = self.dialog(lang, initial)
                self.assertEqual(d.action, "clarify")
                self.assertIn(street, d.respond(choose))
                self.assertEqual(d.last.args, ("123",))
                self.assertIn(street, d.respond(repeat))
                self.assertEqual(d.action, "repeat")
                d.respond("Әрі қарай қазақша сөйлесейікші" if lang == "ru" else "По-русски, пожалуйста")
                self.assertEqual(d.lang, "kk" if lang == "ru" else "ru")
                self.assertIn(street, d.respond("Қайталаңыз" if lang == "ru" else "Повтори"))

    def test_location_question_is_not_personal_assignment(self):
        for lang, question, street in [
            ("ru", "Где мой участок номер 45?", "Кораблей"),
            ("ru", "На какую улицу и к какому дому ехать на участок 45?", "Кораблей"),
            ("kk", "Менің 45 учаскем қайда орналасқан?", "Кораблей"),
            ("kk", "45 учаскеге қай көшеге баруым керек?", "Кораблей"),
        ]:
            with self.subTest(question=question):
                d = self.dialog(lang)
                self.assertIn(street, d.respond(question))
                self.assertEqual(d.last.kind, "station")

    def test_unsupported_qualifiers(self):
        for lang, q in [
            ("ru", "Я прикреплён к участку 45 в Лазурске?"),
            ("ru", "Где мне голосовать в Лазурске, участок 45?"),
            ("ru", "На каком этаже участок 45 в Лазурске?"),
            ("ru", "На какой улице участок 45 в Лазурске по улице Лунной?"),
            ("ru", "Где участок 45 в Лазурске из города Речного?"),
            ("ru", "Участок 123 в Янтарске. Там есть пандус?"),
            ("ru", "Где участок 45 в неизвестном посёлке?"),
            ("kk", "Менің 45 учаскем осы ма?"),
            ("kk", "Мен 45 учаскеге тіркелгенмін бе?"),
            ("kk", "Лазурск қаласында 45 учаскеде лифт бар ма?"),
            ("kk", "Лазурск қаласындағы 45 учаске Лунная көшесінде ме?"),
            ("kk", "Лазурск қаласындағы 45 учаске қай қабатта орналасқан?"),
        ]:
            with self.subTest(q=q):
                d = self.dialog(lang)
                d.respond(q)
                self.assertFalse(d.last.source)
                self.assertNotEqual(d.action, "find_precinct")

    def test_conditioned_responses(self):
        for lang, q, article, point in [
            ("ru", "Занятие закончено. Кому я должен вернуть наушники?", "2-1", "2"),
            ("kk", "Сабақ аяқталды. Кімге құлаққапты қайтаруым қажет?", "2-1", "2"),
            ("ru", "Во время уборки зала где макет?", "3", "2"),
            ("kk", "Залды тазалап жатқанда макет қайда тұрады?", "3", "2"),
        ]:
            with self.subTest(q=q):
                d = self.dialog(lang, q)
                self.assertTrue(d.last.source)
                self.assertEqual(d.last.args[:2], (article, point))

    def test_no_implicit_language_switch_or_residual_position(self):
        d = self.dialog("ru", "Участок 123")
        d.respond("Янтарск қаласында")
        self.assertEqual(d.lang, "ru")
        d.respond("Әрі қарай қазақша сөйлесейікші")
        self.assertEqual(d.lang, "kk")
        d.respond("Сеансты аяқтаңыз")
        self.assertIsNone(d.lang)
        d.respond("Продолжите на русском языке, пожалуйста")
        self.assertEqual(d.lang, "ru")
        self.assertNotIn("Лунная", d.respond("Повторите адрес"))
        self.assertFalse(d.last.source)
