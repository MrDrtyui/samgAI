"""No model, microphone, file creation, or subprocess required."""
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import speech


def heard(text="", level=.8, lang="ru", engine="giga-vosk/ctc", uncertain=False):
    return speech.Recognition(text, lang, engine, level, uncertain)


def microphone():
    v = speech.Voice.__new__(speech.Voice)
    v.input_id = v.output_id = None
    v.allowed = v.wake_enabled = True
    v._detect = Mock(return_value=("", 1.))
    v.on_interrupt = Mock()
    v.on_pause = Mock()
    v._recover_stop = Mock(return_value="Стоп")
    return v


class Microphone(unittest.TestCase):
    def diagnose(self, kk, ru):
        device = SimpleNamespace(
            query_devices=Mock(return_value={"default_samplerate":16000}),
            check_input_settings=Mock(),
            check_output_settings=Mock(),
        )
        v = microphone()
        v.speak = Mock()
        v.record = Mock(return_value=object())
        v.transcribe = Mock(side_effect=[kk,ru])
        with patch.dict(sys.modules, sounddevice=device):
            return v.diagnose(threading.Event(), Mock())

    def test_both_words(self):
        self.assertTrue(self.diagnose(heard("Көмек!",lang="kk"), heard("Помощь.")))

    def test_no_help_substrings_or_uncertain_diagnostics(self):
        for text,lang in (
            ("көмекші","kk"), ("көмек керек емес","kk"), ("помощник","ru"),
            ("не нужна помощь","ru"), ("помощ","ru"), ("помощь 45","ru"),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.diagnose(heard(text if lang=="kk" else "көмек",lang="kk"),
                              heard(text if lang=="ru" else "помощь"))
        for rec in (heard("помощь",.12), heard("помощь",lang="kk"),
                    heard("помощь",engine="giga-vosk/conflict"),
                    heard("помощь",uncertain=True), heard("помощь",float("nan"))):
            with self.subTest(rec=rec), self.assertRaises(ValueError):
                self.diagnose(heard("көмек",lang="kk"),rec)

    def run_barge(self, primary, backup=True, spoken=""):
        v = microphone()
        stopped = threading.Event()
        pcm = object() if primary is not None else None
        def capture(*args):
            if v._capture.call_count == 1:
                return (pcm, object()) if backup else pcm
            stopped.set()
        v._capture = Mock(side_effect=capture)
        v.transcribe = Mock(return_value=primary)
        v._interrupt(stopped,threading.Event(),[],lambda:0,
                     primary.lang if primary else "ru",spoken)
        return v

    def test_secondary_stop_cannot_override_a_decision(self):
        for result in (
            heard("не останавливайся"), heard("не стоп"), heard("тоқтама",lang="kk"),
            heard("тоқтатпаңыз",lang="kk"), heard("жоқ",lang="kk"), heard("нет"),
            heard("жалғастыр",lang="kk"), heard("помощь"), heard("пять"), heard("2"),
            heard("сорок пять"), heard("қазақша",lang="kk"), heard("Лазурск"), heard("да"),
            heard("стоп",.14), heard("самғау",.20,lang="kk"), heard("тоқта",.37,lang="kk"),
            heard("",0,engine="giga-vosk/conflict"), heard("",0,uncertain=True),
        ):
            with self.subTest(result=result):
                v = self.run_barge(result)
                v.on_pause.assert_not_called()
                v.on_interrupt.assert_not_called()
                v._recover_stop.assert_not_called()

    def test_backup_stop_on_masked_audio(self):
        for result in (None, heard("",0), heard("а",.18,lang="kk")):
            with self.subTest(result=result):
                v = self.run_barge(result)
                v.on_pause.assert_called_once()
                v._recover_stop.assert_called_once()
                self.assertEqual(v.transcribe.call_count,int(result is not None))
                v.on_interrupt.assert_not_called()

    def test_stop_wake_and_playback_veto(self):
        for text,lang in (("Стоп","ru"), ("Тоқта","kk"), ("Самгау","ru"), ("Самғау","kk")):
            with self.subTest(text=text):
                v = self.run_barge(heard(text,lang=lang))
                self.assertEqual(v.on_pause.call_count,int(text in ("Стоп","Тоқта")))
                self.assertEqual(v.on_interrupt.call_count,int(text in ("Самгау","Самғау")))
                v._recover_stop.assert_not_called()
                v = self.run_barge(heard(text,lang=lang),spoken=text+"!")
                v.on_pause.assert_not_called()
                v.on_interrupt.assert_not_called()

    def test_low_confidence_wake(self):
        v = microphone()
        v._capture = Mock(return_value=object())
        v.transcribe = Mock(side_effect=[heard("Самғау",.2,"kk"), heard("Самгау")])
        self.assertFalse(v.wake(threading.Event()))
        self.assertTrue(v.wake(threading.Event()))

    def test_no_second_pause_classifier_after_primary_decision(self):
        v = microphone()
        v.engine = "giga-vosk"
        v.hints = {}
        v._process = Mock()
        v._detect.return_value = ("Пауза",.05)
        with patch.object(speech,"speech_like",return_value=True):
            for original in (heard("помощь"), heard("не останавливайся"),
                             heard("стоп",.20), heard("",0,engine="giga-vosk/conflict")):
                v._process.request.return_value = vars(original), b""
                result = v.transcribe([0.0]*8000,"ru",command=True)
                self.assertEqual(result,original)
        v._detect.assert_not_called()


class WorkerSpawn(unittest.TestCase):
    def test_invocation(self):
        script=Path(speech.__file__).resolve()
        for win,frozen,embedded,expected in (
            (True,False,True,["-IB","-X","utf8",str(script.with_name("app.py")),"--voice-worker"]),
            (True,False,False,["-B",str(script),"--voice-worker","root"]),
            (False,False,True,["-B",str(script),"--voice-worker","root"]),
            (False,True,True,["--voice-worker"]),
        ):
            seen=[]
            def present(path):
                seen.append(path)
                return embedded
            with (self.subTest(win=win,frozen=frozen,embedded=embedded),
                  patch.object(speech,"WIN",win),
                  patch.object(sys,"frozen",frozen,create=True),
                  patch.object(Path,"is_file",present),
                  patch.object(speech.subprocess,"Popen") as call):
                speech._Process._spawn(SimpleNamespace(root="root"))
                self.assertEqual(call.call_args.args[0],[sys.executable,*expected])
                self.assertEqual(seen,[script.parent/"runtime/python.exe"] if win and not frozen else [])
                self.assertEqual(call.call_args.kwargs["env"]["PYTHONDONTWRITEBYTECODE"],"1")


if __name__=="__main__":
    unittest.main()
