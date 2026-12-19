"""Controlled events only. No model, human participant, audio device, or real consent."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import engine
import materials
from speech import Recognition
from training import Guide


ROOT = Path(materials.__file__).resolve().parent


class AudioBoundary:
    """Trace the actual Controller request path with synthetic test strings."""
    allowed = True
    wake_enabled = False

    def __init__(self):
        self.inputs = []
        self.spoken = []
        self.heard = []
        self.recorded = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.hold = False
        self.no_device = False

    def record(self, stop, cancel, state, lang):
        self.recorded.append(lang)
        if self.no_device:
            raise OSError()
        state("Слушаю" if lang == "ru" else "Тыңдап тұрмын")
        return self.inputs.pop(0)

    def transcribe(self, sample, lang, cancel):
        self.heard.append(lang)
        return sample

    def speak(self, text, rate, cancel, *, lang):
        self.spoken.append((lang, text))
        if self.hold:
            self.hold = False
            self.started.set()
            self.release.wait(2)

    def stop(self):
        if self.started.is_set():
            self.release.set()

    def close(self):
        self.release.set()


class GuideFlow(unittest.TestCase):
    """Exercise Guide + App + Controller + Dialogue + real demo Index, offline."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = patch.multiple(app, DEMO=True, MODE="demo", HOME=self.home)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.events = []
        self.ready = threading.Event()

        def send(**event):
            self.events.append(event)
            if event == {"status": app.READY}:
                self.ready.set()

        a = self.a = app.App.__new__(app.App)
        a.send, a.admin, a.deployed = send, False, False
        a.guide = self.guide = Guide(self.home)
        a.voice = self.voice = AudioBoundary()
        database = materials.demo(ROOT)
        a.index = engine.Index(SimpleNamespace(
            load=lambda: (1, database, None), find=lambda *_: []
        ))
        a.enc, a.router, a.diagnostic = None, None, ""
        a.reset()
        self.addCleanup(self.voice.close)
        self.wait_ready()

    def wait_ready(self):
        self.assertTrue(self.ready.wait(2), self.events[-2:])
        self.ready.clear()

    def event(self, op, *, wait=True, **kw):
        self.a.event(dict(op=op, **kw))
        if wait:
            self.wait_ready()

    def step(self, value, *, wait=True, revision=None):
        step = self.guide.revision if revision is None else revision
        self.event("guide", value=value, step=step, wait=wait)

    def question(self, q, *, voice=True, wait=True, uncertain=False):
        if voice:
            self.voice.inputs.append(Recognition(q, self.a.ctrl.d.lang, "test-boundary", .89, uncertain))
            self.event("query", wait=wait)
        else:
            self.event("query", q=q, wait=wait)

    def begin(self, lang):
        self.question("Русский" if lang=="ru" else "Қазақша", voice=False)
        self.step("start")
        self.assertEqual(self.guide.lang, lang)

    def test_language_required_before_start(self):
        self.step("start")
        self.assertFalse(self.guide.active)
        self.assertEqual([lang for lang,_ in self.voice.spoken[-2:]], ["kk","ru"])
        self.begin("kk")
        self.question("123 учаске қайда")
        self.assertEqual(self.voice.heard,["kk"])
        self.assertTrue(self.guide.phase)
        self.assertFalse(self.guide.ready)

    def test_microphone_path_retries_cancellation_and_no_implicit_save(self):
        self.begin("ru")
        self.question("",uncertain=True)
        self.assertFalse(self.guide.ready or self.guide.phase)
        self.question("Где участок 123?")
        self.assertTrue(self.guide.phase)
        self.step("repeat")
        self.assertTrue(self.guide.phase)
        self.assertFalse(self.guide.answers)
        self.question("Второй город")
        self.assertFalse(self.guide.ready)
        self.step("pass")
        self.assertFalse(self.guide.answers)
        self.question("Где участок 123?")
        self.question("Первый город")
        self.assertTrue(self.guide.ready)
        self.assertFalse(self.guide.used_text)
        self.step("pass")
        self.voice.hold = True
        self.question("Список кандидатов",wait=False)
        self.assertTrue(self.voice.started.wait(2))
        self.assertTrue(self.guide.phase)
        self.question("Кто второй?")
        self.assertTrue(self.voice.release.is_set())
        self.assertTrue(self.guide.ready)
        self.assertEqual(self.a.ctrl.d.item,2)
        self.assertEqual(self.a.ctrl.d.pos,3)  # spoken hint did not advance the list
        self.step("pass")
        self.question("Қазақша жауап беріңіз")
        self.assertEqual(self.a.ctrl.d.lang,"kk")
        self.assertEqual(self.a.ctrl.d.item,2)
        self.question("Дереккөз")
        self.assertTrue(self.guide.ready)
        self.assertTrue(self.a.ctrl.d.last.source)
        self.assertEqual(self.voice.heard[-2:],["ru","kk"])
        self.assertEqual(self.voice.spoken[-1][0],"kk")
        self.step("pass")
        self.assertTrue(self.guide.ready)
        self.step("pass")  # subjective rating, no more speech input needed
        self.assertTrue(self.guide.consent)
        self.assertFalse(self.guide.file.exists())
        self.step("cancel")
        self.assertFalse(self.guide.active or self.guide.answers or self.guide.file.exists())
        self.assertFalse(self.a.ctrl.d.last.source or self.a.ctrl.d.parts or self.a.ctrl.d.context)

    def test_no_microphone_text_fallback_and_consent(self):
        self.begin("kk")
        self.voice.no_device = True
        self.question("123 учаске қайда")
        self.assertFalse(self.guide.ready)
        self.assertFalse(self.voice.heard)
        self.event("mute",value=True)
        self.question("123 учаске қайда",voice=False)
        self.question("Бірінші қала",voice=False)
        self.assertTrue(self.guide.ready and self.guide.used_text)
        self.step("pass")
        self.question("Кандидаттар тізімі",voice=False)
        self.question("Екінші адам кім?",voice=False)
        self.step("pass")
        self.question("Русский",voice=False)
        self.question("назови источник",voice=False)
        self.assertTrue(self.guide.ready)
        self.step("pass")
        self.step("fail")
        self.assertTrue(self.guide.consent)
        self.assertFalse(self.guide.file.exists())
        revision = self.guide.revision
        self.step("save")
        self.step("save", revision=revision,wait=False)
        rows=self.guide.file.read_text(encoding="utf8").splitlines()
        self.assertEqual(len(rows),1)
        self.assertEqual(json.loads(rows[0]),
                         {"version":1,"lang":"kk","results":["pass"]*3+["fail"]})
        self.assertFalse(self.guide.active or self.guide.lang or self.guide.answers)
        self.assertFalse(self.voice.heard)

    def test_stale_clicks_and_premature_save(self):
        self.begin("ru")
        revision = self.guide.revision
        self.step("save",wait=False)
        self.step("fail")
        self.step("fail",revision=revision,wait=False)
        self.step("save",wait=False)
        self.assertEqual(self.guide.answers,["fail"])
        self.step("fail")
        self.assertFalse(self.guide.roster)
        self.question("Список кандидатов")
        self.assertTrue(self.guide.roster)
        self.question("Источник")
        self.assertFalse(self.guide.ready)  # no language switch yet
        self.step("fail")
        self.voice.hold=True
        self.step("fail",wait=False)
        self.assertTrue(self.voice.started.wait(2))
        self.step("save",wait=False)
        self.assertFalse(self.guide.file.exists())
        self.step("cancel")
        self.assertFalse(self.guide.active or self.guide.file.exists())

    def test_expiry_and_spoken_finish(self):
        self.begin("ru")
        self.step("fail")
        self.question("завершить сеанс")
        self.assertFalse(self.guide.active or self.guide.answers or self.guide.file.exists())
        self.begin("kk")
        self.step("fail")
        self.a.ctrl.t -= 121
        self.a.ctrl.tick()
        self.wait_ready()
        self.assertTrue(self.a.ctrl.warn)
        self.a.ctrl.t -= 31
        self.a.ctrl.tick()
        self.wait_ready()
        self.assertFalse(self.guide.active or self.guide.answers or self.guide.file.exists())

    def test_save_error_does_not_claim_success_or_lose_opt_out(self):
        self.begin("kk")
        for _ in range(4):
            self.step("fail")
        with patch("training.os.open",side_effect=OSError):
            self.step("save")
        self.assertTrue(self.guide.consent)
        self.assertFalse(self.guide.file.exists())
        self.assertIn("Сақтау мүмкін болмады",self.voice.spoken[-1][1])
        self.step("cancel")
        self.assertFalse(self.guide.active or self.guide.file.exists())

    def test_real_work_mode_has_no_guide(self):
        with patch.object(app,"DEMO",False):
            self.step("start",wait=False)
            self.assertFalse(self.guide.active or self.guide.file.exists())

    def test_consent_requires_key_not_spoken_number(self):
        self.begin("ru")
        for _ in range(4):
            self.step("fail")
        self.question("пять")
        self.assertTrue(self.guide.consent)
        self.assertFalse(self.guide.file.exists())
        self.question("завершить сеанс",voice=False)
        self.assertFalse(self.guide.active or self.guide.answers or self.guide.file.exists())

    def test_no_model_no_microphone_still_permits_opt_out(self):
        self.a.deployed = True
        self.voice.allowed = False
        self.a.ctrl.mute = True
        self.begin("kk")
        self.step("fail")
        self.question("завершить сеанс",voice=False)
        self.assertFalse(self.guide.active or self.guide.answers or self.guide.file.exists())

    def test_admin_never_inherits_ratings(self):
        self.begin("ru")
        self.step("fail")
        self.a.retry = 0
        self.voice.devices = lambda: {}
        (self.home/"access").touch()
        with patch.object(app,"auth",return_value=True):
            self.event("login",password="",wait=False)
        self.assertTrue(self.a.admin)
        self.assertFalse(self.guide.active or self.guide.answers or self.guide.file.exists())
        event = next(e for e in reversed(self.events) if e.get("admin"))
        self.assertFalse(event["guide"] or event["guideText"])
        self.assertTrue(event["clear"])


if __name__=="__main__":
    unittest.main()
