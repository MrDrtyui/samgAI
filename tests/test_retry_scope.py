"""Number conflicts discard the question, so a later number needs its own role."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import checks
from engine import Index
from materials import Store, demo
from session import Controller, Dialogue


ROOT = next(p for p in Path(__file__).resolve().parents if (p / "demo/law.txt").is_file())
ROSTER = {"ru": "Назовите кандидатов", "kk": "Кандидаттар"}
SOURCE = {"ru": "источник", "kk": "дереккөз"}
REPEAT = {"ru": "повторить", "kk": "қайтала"}


class RetryScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.index = Index(Store(Path(folder.name) / "db"), new=demo(ROOT))

    def start(self, lang, query=None):
        d = Dialogue(self.index, True)
        d.lang = lang
        d.respond(query or ROSTER[lang])
        self.assertTrue(d.context or d.source)
        d.rate = -2
        return d

    def assert_clear(self, d):
        self.assertFalse(d.source or d.context or d.last.args or d.last.text)
        self.assertFalse(d.last.article or d.last.campaign or d.last.full)
        self.assertFalse(d.parts or d.pos or d.item or d.whole or d.single)

    def test_microphone_conflict_clears_previous_reference(self):
        for lang, followups in [
            ("ru", ("источник", "один", "повторить", "целиком", "продолжи", "следующий")),
            ("kk", ("дереккөз", "бір", "қайтала", "толық", "жалғастыр", "келесі")),
        ]:
            for command in followups:
                with self.subTest(lang=lang, command=command):
                    d = self.start(lang)
                    old = d.source
                    self.assertTrue(d.last.campaign)
                    voice = Mock(wake_enabled=False)
                    voice.transcribe.return_value = SimpleNamespace(text="", uncertain_number=True)
                    controller = Controller(d, voice, Mock())
                    controller.run(None, controller.cancel, controller.stop, None)
                    prompt = voice.speak.call_args.args[0]
                    self.assertIn("F10", prompt)
                    self.assertIn("весь вопрос" if lang == "ru" else "толық", prompt)
                    self.assertEqual(d.lang, lang)
                    self.assertEqual(d.rate, -2)
                    self.assert_clear(d)
                    self.assertNotEqual(d.respond(command), old)
                    self.assert_clear(d)

    def test_conflicting_number_cannot_fill_any_old_slot_or_invoke_router(self):
        for lang, prior, numbers in [
            ("ru", ("Участок 123", "Участок 45", "Статья 3"), ("три", "номер 45", "второй")),
            ("kk", ("123 учаске", "45 учаске", "3-бап"), ("үш", "нөмірі 45", "екінші")),
        ]:
            for query in prior:
                with self.subTest(lang=lang, query=query):
                    d = self.start(lang, query)
                    prompt = d.retry(True)
                    self.assert_clear(d)
                    d.router = Mock()
                    for number in numbers:
                        self.assertEqual(d.respond(number), prompt)
                        self.assert_clear(d)
                    d.router.route.assert_not_called()

    def test_probe_and_local_dialogue_accept_fresh_question(self):
        for lang, fresh, law in [
            ("ru", "Участок 45", "Статья 3"),
            ("kk", "45 учаске", "3-бап"),
        ]:
            d = self.start(lang)
            probe = checks._DialogueProbe.__new__(checks._DialogueProbe)
            probe.current = d
            probe.lang = lang
            reply = probe.handle({"op": "retry", "number": True})
            self.assertEqual(reply, {"answer": self.start(lang).retry(True), "lang": lang})
            self.assert_clear(d)
            self.assertEqual(d.respond(REPEAT[lang]), reply["answer"])
            self.assertIn("Кораблей", d.respond(fresh))
            self.assertEqual(d.action, "find_precinct")
            self.assertTrue(d.source)
            self.assertEqual(d.respond(SOURCE[lang]), d.source)
            d.retry(True)
            d.respond(law)
            self.assertTrue(d.last.article)
            self.assertEqual(d.action, "search_law")
            self.assertTrue(d.source)

    def test_fresh_clarification_and_new_list_restore_normal_followups(self):
        for lang, city, pick in [
            ("ru", "Участок 123", "первый"),
            ("kk", "123 учаске", "бірінші"),
        ]:
            d = self.start(lang)
            d.retry(True)
            d.respond(city)
            self.assertEqual(d.context, "123")
            d.respond(pick)
            self.assertEqual(d.action, "find_precinct")
            d.retry(True)
            d.respond(ROSTER[lang])
            d.respond(pick)
            self.assertEqual(d.action, "select")

    def test_silence_switch_finish_and_reset(self):
        for lang, switch, number, finish in [
            ("ru", "Қазақша", "қырық бес", "Сеансты аяқтаңыз"),
            ("kk", "Русский", "сорок пять", "Завершить сеанс"),
        ]:
            d = self.start(lang)
            old = d.source
            d.retry(False)
            self.assertEqual(d.respond(SOURCE[lang]), old)
            d.retry(True)
            d.respond(switch)
            self.assertNotEqual(d.lang, lang)
            d.retry(False)
            self.assertIn("F10", d.respond(number))
            self.assert_clear(d)
            self.assertEqual(d.respond(finish), d.hello)
            self.assert_clear(d)
            self.assertIsNone(d.lang)
            self.assertEqual(d.rate, 0)
            self.assertFalse(d.needs_number_scope)


if __name__ == "__main__":
    unittest.main()
