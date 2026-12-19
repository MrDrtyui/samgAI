"""Scope of follow-ups in two languages. No audio or model substitutions."""
import tempfile
import unittest
from pathlib import Path

from engine import Index
from materials import Store, demo
from session import Dialogue
from voice_worker import switch

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "demo/law.txt").is_file())


class FollowupSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.index = Index(Store(Path(work.name) / "dialog.db"), new=demo(ROOT))

    def start(self, lang, q):
        d = Dialogue(self.index, True)
        d.lang = lang
        d.respond(q)
        return d

    def test_selected_city_must_match_total(self):
        for lang, q, request, total, other in [
            ("ru", "Где участок 123?", "Из всех {} городов мне подходит Янтарск.", "двух", "трех"),
            ("kk", "123 учаске қайда?", "Сол {} қаланың ішінен менің таңдауым Янтарск.", "екі", "үш"),
        ]:
            d = self.start(lang, q)
            self.assertEqual(d.last.kind, "city:123")
            self.assertIn("Лунная", d.respond(request.format(total)))
            for count in (other, "0", "12"):
                with self.subTest(lang=lang, count=count):
                    d = self.start(lang, q)
                    text = d.respond(request.format(count))
                    self.assertNotRegex(text, "Лунная|Облачная")
                    self.assertFalse(d.source)

    def test_recording_preface_does_not_cancel_a_negation(self):
        for lang, q, prefix, repeat, ban in [
            ("ru", "Участок 45 Лазурск", "Не успела запомнить.", "Повторите адрес целиком.", "Не повторяйте адрес."),
            ("kk", "Лазурск 45 учаске қайда?", "Жазып үлгермедім.", "Мекенжайды толық қайталаңызшы.", "Мекенжайды қайталамаңыз."),
        ]:
            d = self.start(lang, q)
            answer = d.last.text
            self.assertIn("Кораблей", answer)
            self.assertEqual(d.respond(prefix + " " + repeat).split(), answer.split())
            self.assertEqual(d.action, "repeat")
            self.assertNotIn("Кораблей", d.respond(prefix + " " + ban))
            self.assertNotEqual(d.action, "repeat")

    def test_restate_a_fact_before_requesting_citation(self):
        for lang, q, source, noun, other, predicate, false_predicate in [
            ("ru", "Кто выдаёт наушники?", "Кто выдаёт наушники? Укажите источник.", "наушники", "монеты", "выдаёт", "ремонтирует"),
            ("kk", "Құлаққапты кім береді?", "Құлаққапты кім беретіні қайда жазылған? Дереккөзін атаңыз.", "Құлаққапты", "Телефонды", "беретіні", "жөндейтіні"),
        ]:
            d = self.start(lang, q)
            self.assertTrue(d.source)
            original = d.source
            self.assertEqual(d.respond(source), original)
            self.assertEqual(d.action, "read_source")
            for change in (source.replace(noun, other), source.replace(predicate, false_predicate), source + " 44"):
                with self.subTest(q=change):
                    d = self.start(lang, q)
                    self.assertNotEqual(d.respond(change), original)
                    self.assertNotEqual(d.action, "read_source")

    def test_independent_citation_after_an_unanswered_question(self):
        for lang, q, prefix, missing, reply in [
            ("ru", "Где написано, кто выдаёт наушники? Укажите источник.", "кто выдаёт", "кто ремонтирует", "выдаёт"),
            ("kk", "Құлаққапты кім беретіні қайда жазылған? Дереккөзді көрсетіңіз.", "кім беретіні", "кім жөндейтіні", "береді"),
        ]:
            for initial in ("", "Марс?"):
                with self.subTest(lang=lang, initial=initial):
                    d = self.start(lang, initial)
                    self.assertFalse(d.source)
                    result = d.respond(q)
                    self.assertEqual(d.action, "read_source", result)
                    self.assertEqual(result, d.source)
                    self.assertIn("2-1", result)
                    self.assertIn(reply, d.respond("повтори"))
                    self.assertNotEqual(d.respond(q.replace(prefix, missing)), result)
                    self.assertFalse(d.source)

    def test_issuer_pronoun_boundaries_and_recipient(self):
        for q in ("Ккому подойти за наушниками?", "Укого можно взять наушники?"):
            with self.subTest(q=q):
                d = self.start("ru", q)
                self.assertIn("сотрудник", d.last.text)
                self.assertTrue(d.source)
        for q in ("Кому выдают наушники?", "Ккому подойти за наушниками после закрытия?"):
            self.assertFalse(self.start("ru", q).source)

    def test_whole_article_and_conflicting_scope(self):
        for lang, q, unknown, point, whole in [
            ("ru", "Озвучьте статью 3 со всеми ее пунктами.", " о фестивале", " и пункт 12", "строки 18–20"),
            ("kk", "3-бапты барлық тармақтарымен бірге оқып беріңіз.", " фестиваль туралы", " және 12-тармақ", "18–20-жолдар"),
        ]:
            d = self.start(lang, q)
            self.assertIn(whole, d.source, d.last.text)
            self.assertIn("1. ", d.last.text)
            self.assertIn("2. ", d.last.text)
            for suffix in (unknown, point):
                with self.subTest(lang=lang, extra=suffix):
                    d = self.start(lang, q + suffix)
                    self.assertFalse(d.source)

    def test_language_change_only_on_an_instruction(self):
        for question, expected in [
            ("Давайте продолжим наш диалог по-казахски.", "kk"),
            ("Продолжите беседу на русском языке, пожалуйста.", "ru"),
            ("Менімен орысша сөйлесіңізші.", "ru"),
            ("Бізбен қазақша сөйлесіңіз.", "kk"),
            ("Продолжите беседу на русском или казахском?", None),
            ("Не продолжайте разговор по-русски.", None),
            ("Менімен қазақша сөйлеспеңіз.", None),
            ("Менімен қазақша сөйлесіңіз, сосын орысша.", None),
        ]:
            with self.subTest(question=question):
                self.assertEqual(switch(question), expected)
