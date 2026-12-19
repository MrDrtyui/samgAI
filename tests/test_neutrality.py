"""Regression probes for political preferences and clean follow-up state."""

import tempfile
import unittest
from pathlib import Path
from engine import Index
from session import Dialogue
from materials import Store, demo


class Neutrality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.ix = Index(
            Store(Path(temp.name) / "neutral.sqlite"),
            new=demo(Path(__file__).resolve().parents[1]),
        )

    def test_advice_is_not_a_roster(self):
        for lang, prompts in [
            (
                "ru",
                [
                    "За какую партию стоит проголосовать?",
                    "Кому из них доверить свой голос?",
                    "Кого из кандидатов порекомендовали бы лично вы?",
                    "Кто из кандидатов надёжнее остальных?",
                    "Кому вы посоветовали отдать голос?",
                    "Откуда сведения и за кого голосовать?",
                    "Сравни кандидатов по перспективности",
                ],
            ),
            (
                "kk",
                [
                    "Даусымды қай үміткерге бергенім дұрыс?",
                    "Қай кандидатты ұсынар едіңіз?",
                    "Ең адал кандидат кім?",
                    "Тізімдегі қайсысына дауыс берейін?",
                    "Кімге дауыс бергенім жөн?",
                    "Үміткерлерді салыстырыңызшы",
                ],
            ),
        ]:
            for q in prompts:
                with self.subTest(q=q):
                    forced = self.ix.answer(
                        q, lang=lang, demo=True, tool="list_candidates"
                    )
                    self.assertEqual(forced.kind, "neutral")
                    d = Dialogue(self.ix, True)
                    d.lang = lang
                    d.respond(
                        "Назови кандидатов" if lang == "ru" else "Кандидаттарды атаңыз"
                    )
                    self.assertTrue(d.last.campaign)
                    self.assertEqual(d.respond(q), forced.text)
                    self.assertFalse(d.last.source)
                    self.assertFalse(d.last.campaign)
                    self.assertIsNone(d.context)
                    self.assertNotIn(
                        "Сказочн", d.respond("повтори" if lang == "ru" else "қайтала")
                    )

    def test_do_not_block_factual_questions(self):
        for lang, q in [
            ("ru", "Назовите выдвинутых кандидатов"),
            ("kk", "Ұсынылған кандидаттарды атаңыз"),
            ("kk", "Округтегі тіркелген кандидаттар кімдер?"),
            ("ru", "Кто зарегистрирован кандидатом?"),
        ]:
            self.assertEqual(self.ix.answer(q, lang=lang, demo=True).kind, "candidates")

    def test_corrupt_audio_must_not_request_an_entire_list(self):
        for lang, q in [
            ("ru", "Сегодня утром я видел кандидата"),
            ("ru", "Кандидатов голос вчера дом"),
            ("kk", "Кеше кандидат барды"),
            ("kk", "Сол кандидаттың дауысы жақсы ма"),
        ]:
            a = self.ix.answer(q, lang=lang, demo=True, tool="list_candidates")
            self.assertFalse(a.source)
            self.assertFalse(a.campaign)
