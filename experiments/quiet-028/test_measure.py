"""Instrument checks with synthetic arrays and simulated pipes only."""

import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure as m


class DummyVoice:
    def __init__(self, root):
        self.engine = "giga-vosk"
        self._process = SimpleNamespace()
        self.outputs = 0
        self.uncertain = False

    def configure(self, **kw):
        if kw != {"wake": False, "barge": False}:
            raise ValueError("unexpected playback settings")

    def transcribe(self, pcm, lang, cancel):
        return SimpleNamespace(
            text="DEMO question",
            engine="giga-vosk",
            lang=lang,
            uncertain_number=self.uncertain,
        )

    def speak(self, text, rate, cancel, lang):
        if text != "DEMO response":
            raise ValueError("Not the first line")
        for _ in range(3):
            if cancel.is_set():
                return
            self.outputs += 1
            self._play(np.full(256, 0.5, dtype="float32"), 22050, cancel, spoken=text)

    def tts_engine(self, lang):
        return "Piper"


class DummyDialogue:
    def begin(self, env, lang):
        self.lang = lang
        self.rate = 0
        self.action = "search_law"
        self.trace = [{"ms": 4.5}, {"ms": 5.5}]
        self.index = SimpleNamespace(ms=2)
        return self

    def respond(self, q):
        return "DEMO response\nline two"

    def retry(self, number):
        return "DEMO response"


class Instrument(unittest.TestCase):
    def test_fixed_sample_p95_and_warmup(self):
        rows = []
        for i, code in enumerate(m.PLAN):
            rows.append(
                dict.fromkeys(m.STAGES, 10000 if not i else i)
                | {
                    "id": code,
                    "warmup": not i,
                    "llm_calls": 1,
                    "errors": [],
                    "retry": False,
                }
            )
        rows[-1].update(
            llm_ms=None,
            search_ms=None,
            llm_calls=0,
            retry=True,
            errors=["asr_uncertain"],
        )
        summary = m.summarize(rows)
        self.assertEqual(summary["asr_ms"], {"warm_n": 8, "p50": 4.5, "p95": 8})
        self.assertEqual(summary["llm_ms"], {"warm_n": 7, "p50": 4, "p95": 7})
        self.assertEqual(summary["checked_response_pcm_ms"]["warm_n"], 7)
        self.assertEqual(summary["retry_n"], 1)
        self.assertEqual(m.distribution([]), {"warm_n": 0, "p50": None, "p95": None})

    def test_clock_boundaries_and_privacy(self):
        for retry in (True, False):
            voice = m.voice_for(SimpleNamespace(Voice=DummyVoice), Path("."), ".", None)
            voice.uncertain = retry
            with patch.object(
                m.time,
                "perf_counter_ns",
                side_effect=[0, 3_000_000, 8_000_000, 21_000_000, 24_000_000],
            ):
                row = m.measure_one(
                    "S003",
                    "ru",
                    np.zeros(300, dtype="float32"),
                    {},
                    SimpleNamespace(inspect_step=lambda *_: ["missing:DEMO clue"]),
                    DummyDialogue(),
                    voice,
                )
            self.assertEqual(voice.outputs, 1)
            self.assertEqual(row["dialogue_ms"], 13)
            self.assertEqual(row["asr_ms"], 5)
            self.assertEqual(row["tts_first_pcm_ms"], 3)
            self.assertEqual(row["pcm_to_first_pcm_ms"], 21)
            self.assertEqual(row["reset_ms"], 3)
            self.assertEqual(row["llm_ms"], None if retry else 10)
            self.assertEqual(row["search_ms"], None if retry else 2)
            self.assertEqual(row["first_buffer_frames"], 256)
            self.assertNotIn("DEMO", json.dumps(row))
            self.assertEqual(row["errors"], ["asr_uncertain" if retry else "missing"])

    @unittest.skipUnless(sys.platform == "darwin", "macOS libproc")
    def test_sample_memory(self):
        rss = m.RSS()
        rss.track(os.getpid())
        rss.sample()
        self.assertGreater(rss.peak, 0)

    def test_driver_stops_before_audio_device(self):
        sys.path.insert(0, str(m.ROOT))
        import speech

        class Driver(speech.Voice):
            def __init__(self, root):
                super().__init__(root)
                self.engine = "giga-vosk"

        voice = m.voice_for(SimpleNamespace(Voice=Driver), m.ROOT, ".", None)
        self.addCleanup(voice.close)
        with (
            patch.object(
                voice._process,
                "request",
                return_value=({"sr": 22050}, b"\x00\x10" * 4096),
            ) as request,
            patch.object(
                voice._process, "_spawn", side_effect=AssertionError("no worker")
            ),
            patch.object(
                speech.Voice, "_play", side_effect=AssertionError("no speaker")
            ),
        ):
            speaker_cancel = m.threading.Event()
            voice.speak("Проверка. Следующий текст.", 0, speaker_cancel, lang="ru")
            self.assertEqual(request.call_count, 1)
            self.assertTrue(speaker_cancel.is_set())
            self.assertEqual(voice.block[2], 22050)
            self.assertEqual(len(voice.block[1]), 4096)

    def test_audio_hash_guard(self):
        sys.path.insert(0, str(m.ROOT))
        import acceptance
        import speech

        current = dict(m.PINNED)
        current["ru/S003-1.wav"] = "0" * 64
        with (
            patch.object(m, "PINNED", current),
            self.assertRaisesRegex(ValueError, "Pinned"),
        ):
            m.inputs(None, acceptance, speech)


if __name__ == "__main__":
    unittest.main()
