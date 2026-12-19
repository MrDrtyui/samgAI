import io
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from speech import (
    Gate,
    Voice,
    _segments,
    check_audio,
    echo,
    load_wav,
    pronounce,
    speech_like,
)
from voice_text import cardinal
from voice_worker import numeric, read_packet, recognition, send_packet, switch

ROOT = Path(__file__).resolve().parent.parent
DICT = json.loads((ROOT / "pronunciation.json").read_text("utf8"))
try:
    import numpy as np
except ImportError:
    np = None


class SpeechText(unittest.TestCase):
    def test_article_and_precinct(self):
        self.assertEqual(
            pronounce("2-1-бап, № 123", DICT, "kk"),
            "екі сызықша бір бап, нөмір жүз жиырма үш",
        )
        self.assertEqual(
            pronounce("Статья 2-1, № 123", DICT, "ru"),
            "Статья два дефис один, номер сто двадцать три",
        )
        self.assertEqual(cardinal("0045", "kk"), "нөл нөл төрт бес")
        self.assertEqual(cardinal(112004, "ru"), "сто двенадцать тысяч четыре")
        self.assertEqual(cardinal(102101, "ru"), "сто две тысячи сто один")
        self.assertEqual(
            cardinal(324816, "kk"), "үш жүз жиырма төрт мың сегіз жүз он алты"
        )
        for lang in ("ru", "kk"):
            self.assertFalse(
                any(
                    c.isdigit()
                    for c in pronounce(
                        "48/3, 652, 1–5, 1500, 2022. № 10, F10", DICT, lang
                    )
                )
            )

    def test_approved_spelling(self):
        text = "ӘҒҚҢӨҰҮҺІ әғқңөұүһі, Ә. І. Мырзағалиев, Жалғас Тұңғыш"
        self.assertEqual(
            pronounce(text, DICT, "kk"),
            "ӘҒҚҢӨҰҮҺІ әғқңөұүһі, ә і Мырзағалиев, Жалғас Тұңғыш",
        )
        self.assertIn("Республики Казахстан", pronounce("РК", DICT, "ru"))
        self.assertIn("Қазақстан Республикасы", pronounce("ҚР", DICT, "kk"))
        self.assertIn("РК", pronounce("РК", DICT, "kk"))
        with self.assertRaises(ValueError):
            pronounce(text, DICT, "kz")

    def test_date_and_rate(self):
        for date in ("2026-01-10", "10.01.2026"):
            self.assertEqual(
                pronounce(date, DICT, "ru"),
                "десятое января две тысячи двадцать шестого года",
            )
            self.assertEqual(
                pronounce(date, DICT, "kk"), "екі мың жиырма алты жыл он қаңтар"
            )
        self.assertEqual(
            pronounce("2001-02-23", DICT, "ru"),
            "двадцать третье февраля две тысячи первого года",
        )
        self.assertEqual(
            pronounce("2023-03-03", DICT, "ru"),
            "третье марта две тысячи двадцать третьего года",
        )

    def test_model_control(self):
        self.assertNotIn("[", pronounce("[[not a command]]", DICT, "ru"))
        text = "Слово " * 100
        pieces = list(_segments(text))
        self.assertEqual(" ".join(pieces), text.strip())
        self.assertLessEqual(max(map(len, pieces)), 240)
        self.assertTrue(numeric("жүз,"))
        self.assertTrue(numeric("2-1-бап"))
        self.assertFalse(numeric("Қабылова"))
        self.assertTrue(
            recognition("kk", "жүз үш", [("жүз", 0.95), ("үш", 0.25)], "test")[
                "uncertain_number"
            ]
        )
        self.assertEqual(recognition("ru", "123", [("123", 0.25)], "test")["text"], "")
        self.assertEqual(switch("Қазақша жауап беріңіз."), "kk")
        self.assertEqual(switch("Ответь по-русски!"), "ru")
        self.assertIsNone(switch("Где участок в Алматы?"))

    def test_wire_format(self):
        stream = io.BytesIO()
        send_packet(stream, dict(lang="kk", text="Қызметкер"), b"\0\1\2")
        stream.seek(0)
        self.assertEqual(
            read_packet(stream), (dict(lang="kk", text="Қызметкер"), b"\0\1\2")
        )
        with self.assertRaises(EOFError):
            read_packet(stream)
        with self.assertRaises(ValueError):
            read_packet(io.BytesIO(b"\xff" * 8))

    def test_control_only_with_two_matching_passes(self):
        from voice_vosk import Vosk

        model = Vosk.__new__(Vosk)
        with patch.object(
            model, "decode", return_value=("повтори", [("повтори", 1.0)])
        ) as decode:
            for t in (
                "повтори",
                "не повтори",
                "повтори сто",
                "повтори 7",
                "алина сказочная",
                "",
            ):
                self.assertEqual(model.recover_control([], t), t)
            self.assertEqual(
                model.recover_control(range(64000), "по старий"), "по старий"
            )
            decode.assert_not_called()
            self.assertEqual(model.recover_control([], "по старий"), "повтори")
            decode.return_value = ("повтори", [("повтори", 0.87)])
            self.assertEqual(model.recover_control([], "по старий"), "по старий")
            decode.return_value = ("пауза", [("пауза", 1.0)])
            self.assertEqual(model.recover_control([], "по старий"), "по старий")

    def test_repetitions_and_pause(self):
        g = Gate()
        for x in [0.001] * 4 + [0.045] * 10 + [0.001] * 24 + [0.065] * 6:
            self.assertFalse(g.add(x))
        for _ in range(30):
            end = g.add(0.001)
        self.assertTrue(end and g.valid())

    def test_cancellation(self):
        v = Voice(ROOT)
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(InterruptedError):
            v._process.request({}, cancelled)
        self.assertIsNone(v._process.proc)
        self.assertFalse(v.wake(cancelled))

    def test_engine_diagnostics(self):
        v = Voice(ROOT)
        v.configure(2, 3, True, False)
        self.assertEqual(
            (v.input_id, v.output_id, v.wake_enabled, v.barge), (2, 3, True, False)
        )
        self.assertNotEqual(v.tts_engine("kk"), v.tts_engine("ru"))
        self.assertFalse(v.wake(threading.Event()))


@unittest.skipIf(np is None, "requires numpy")
class AudioSamples(unittest.TestCase):
    def test_reject_ambiguous_stop(self):
        from voice_activation import Detector

        detector = Detector.__new__(Detector)
        with (
            patch("voice_activation.features"),
            patch("voice_activation.distance", return_value=0.249),
        ):
            for label in ("Тоқта", "Стоп", "Русский"):
                detector.templates = [(label, object())]
                accepted, distance = detector.match(None, [label])
                self.assertEqual(accepted, label if label == "Русский" else "")
                self.assertEqual(distance, 0.249)

    def test_not_speech(self):
        wave_t = np.arange(16000) / 16000
        for raw in (
            np.zeros(16000),
            np.sin(wave_t * 880 * 2 * np.pi) * np.hanning(16000),
            np.ones(80),
        ):
            self.assertFalse(speech_like(raw))
        v = Voice(ROOT)
        with self.assertRaises(LookupError):
            v.transcribe(np.zeros(16000), "kk")
        v.allowed = True
        self.assertEqual(v.transcribe(np.zeros(16000), "kk").text, "")
        self.assertIsNone(v._process.proc)

    def test_echo_suppression(self):
        rng = np.random.default_rng(134)
        played = rng.normal(size=8000)
        self.assertTrue(echo(played[6000:6800] * 0.1, played))
        self.assertFalse(echo(rng.normal(size=800), played))

    def test_file_formats(self):
        with tempfile.TemporaryDirectory() as work:
            dst = Path(work) / "Құлаққап тест.wav"
            with wave.open(str(dst), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(48000)
                w.writeframes(b"\0" * (4 * 48000))
            self.assertEqual(len(load_wav(dst)), 16000)
            with self.assertRaises(ValueError):
                check_audio(dst)

    def test_wake(self):
        v = Voice(ROOT)
        v.allowed = v.wake_enabled = True
        with (
            patch.object(v, "_capture", return_value=np.zeros(8000)),
            patch.object(
                v, "recognize", side_effect=["Самғау!", "Самгау.", "Просто слово."]
            ),
        ):
            self.assertTrue(v.wake(threading.Event()))
            self.assertTrue(v.wake(threading.Event()))
            self.assertFalse(v.wake(threading.Event()))

    def test_losing_input_does_not_abort_playback(self):
        import sys
        from types import SimpleNamespace

        warned = threading.Event()
        errors = []

        class Stream:
            def __init__(self, **kwargs):
                self.finish = kwargs["finished_callback"]

            def __enter__(self):
                def complete():
                    if not warned.wait(1):
                        errors.append("no warning")
                    self.finish()

                threading.Thread(target=complete, daemon=True).start()
                return self

            def __exit__(self, *unused):
                pass

            def abort(self):
                errors.append("unexpected abort")

        v = Voice(ROOT)
        v.on_warning = lambda lang: warned.set() if lang == "kk" else None
        sd = SimpleNamespace(
            OutputStream=Stream, query_devices=lambda *_: {"default_samplerate": 16000}
        )
        with (
            patch.dict(sys.modules, {"sounddevice": sd}),
            patch.object(v, "_interrupt", side_effect=OSError),
        ):
            v._play(
                np.zeros(16000), 16000, threading.Event(), listen="kk", spoken="Көмек"
            )
        self.assertEqual(errors, [])
        self.assertTrue(v.barge_unavailable)
        v.close()
        self.assertFalse(v.barge_unavailable)
