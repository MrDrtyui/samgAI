"""Playback interruption tests. Run --replay to add saved synthetic WAV mixtures."""

import argparse
import hashlib
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import speech
from voice_activation import Detector
from voice_echo import LABELS, LIMIT, StopRecovery

N = 800


class FrameSource:
    """One input frame per read, with a synchronized playback cursor."""

    def __init__(self, mic, reference, fixed=False):
        self.mic = mic.reshape(-1, N)
        self.ref = reference
        self.fixed = fixed
        self.cursor = 0
        self.stop = threading.Event()

    def current(self):
        return len(self.ref) if self.fixed else self.cursor * N

    def query_devices(self, device, kind):
        return {"default_samplerate": 16000}

    def InputStream(self, *, blocksize, callback, **kwargs):
        if blocksize != N:
            raise ValueError(blocksize)
        self.callback = callback
        return self

    def __enter__(self):
        return self

    @property
    def active(self):
        if self.cursor == len(self.mic):
            self.stop.set()
            data = np.zeros(N, dtype="float32")
        else:
            data = self.mic[self.cursor]
            self.cursor += 1
        self.callback(data[:, None], N, None, SimpleNamespace(input_overflow=False))
        return True

    def __exit__(self, *exc):
        pass


class Trace(speech.Voice):
    def _recover_stop(self, backup):
        result = super()._recover_stop(backup)
        self.log["recovery"].append({"label": result, "lost": backup.lost})
        return result

    def recognize(self, *args):
        text = super().recognize(*args)
        self.log["primary_asr"].append(text)
        return text

    def replay(self, lang, mic, reference, *, fixed=False, spoken=""):
        source = FrameSource(mic, reference, fixed)
        self.log = {"action": "", "primary_asr": [], "recovery": []}
        self.on_interrupt = lambda: self.log.update(action="wake")
        self.on_pause = lambda: self.log.update(action="pause")
        with patch.dict(sys.modules, sounddevice=source):
            self._interrupt(
                source.stop, threading.Event(), reference, source.current, lang, spoken
            )
        return self.log


class StopCheck(unittest.TestCase):
    def test_no_weak_or_wake_proposal(self):
        for label, distance, wanted in [
            ("Стоп", LIMIT["Стоп"], "Стоп"),
            ("Тоқта", LIMIT["Тоқта"], "Тоқта"),
            ("Стоп", LIMIT["Стоп"] + 0.001, ""),
            ("Тоқта", LIMIT["Тоқта"] + 0.001, ""),
            ("Самғау", 0.01, ""),
            ("Самгау", 0.01, ""),
            ("", 0.01, ""),
        ]:
            for lost in (1, 2):
                gate = StopRecovery(speech.Gate(7, 80, 120))
                for i in range(16):
                    value = 0.1 if 3 <= i <= 8 else 0
                    gate.feed(
                        np.full(N, value, dtype="float32"),
                        np.zeros(0),
                        3 <= i < 3 + lost,
                    )
                detect = Mock(return_value=(label, distance))
                self.assertEqual(gate.match(detect), wanted if lost == 2 else "")
                self.assertEqual(detect.call_count, int(lost == 2))
                if lost == 2:
                    self.assertEqual(detect.call_args.args[1], LABELS)

    def test_primary_command_precedes_backup(self):
        for word, spoken, expected in [
            ("самғау", "", "wake"),
            ("тоқта", "", "pause"),
            ("тоқта", "Тоқта!", ""),
            ("самгау", "Самгау", ""),
            ("", "Стоп", ""),
            ("невнятно", "", "pause"),
        ]:
            voice = speech.Voice(ROOT)
            self.addCleanup(voice.close)
            stop = threading.Event()
            backup = Mock()
            backup.match.return_value = "Стоп"
            primary = np.zeros(N)

            def capture(*args, voice=voice, primary=primary, backup=backup, stop=stop):
                if voice._capture.call_count == 1:
                    return primary, backup
                stop.set()

            voice._capture = Mock(side_effect=capture)
            voice._detect = Mock(return_value=("", 1.0))
            voice.recognize = Mock(return_value=word)
            hits = []
            voice.on_interrupt = lambda hits=hits: hits.append("wake")
            voice.on_pause = lambda hits=hits: hits.append("pause")
            voice._interrupt(stop, threading.Event(), None, None, "ru", spoken)
            self.assertEqual(hits, [expected] if expected else [])
            self.assertEqual(voice.recognize.call_count, 1)
            self.assertIs(voice.recognize.call_args.args[0], primary)
            self.assertEqual(backup.match.call_count, int(word in ("", "невнятно")))

    def test_no_backup_asr(self):
        voice = speech.Voice(ROOT)
        self.addCleanup(voice.close)
        backup = Mock()
        backup.match.return_value = "Тоқта"
        voice._capture = Mock(return_value=(None, backup))
        voice.recognize = Mock(side_effect=AssertionError)
        voice.on_interrupt = Mock()
        voice._interrupt(threading.Event(), threading.Event(), None, None, "kk", "")
        voice.on_interrupt.assert_called_once()
        voice.recognize.assert_not_called()

    def test_echo_only(self):
        ref = np.random.default_rng(7).normal(0, 0.04, 80 * N).astype("float32")
        voice = Trace(ROOT)
        self.addCleanup(voice.close)
        for lag in (12, 800, 3000):
            echo = np.pad(0.3 * ref, (lag, 0))[: len(ref)]
            log = voice.replay("ru", echo, ref)
            self.assertEqual(log, {"action": "", "primary_asr": [], "recovery": []})


def replay(full, output):
    from experiments.echo_eval import BASELINE, EVIDENCE, SEED, load, mix, sha, trials

    report = {
        "physical": "NOT_RUN",
        "level": "Voice._interrupt, synthetic playback + microphone callbacks",
        "files": {
            p: sha(ROOT / p)
            for p in (
                "tests/test_echo.py",
                "speech.py",
                "voice_echo.py",
                "voice_activation.py",
                "voice_worker.py",
                "voice_vosk.py",
                "models/activation/templates.npz",
                "experiments/echo_eval.py",
                "evidence/baseline-02/interactive.json",
                "evidence/baseline-02/interactive-barge.json",
                "evidence/echo-vosk.json",
                "evidence/echo-controls.json",
                "evidence/echo-negative.json",
                "evidence/activation-flow.json",
            )
        },
        "results": {},
    }
    suite = json.loads((BASELINE / "interactive-barge.json").read_bytes())
    voice = Trace(ROOT)
    voice.detector = Detector(ROOT / "models/activation/templates.npz")
    voice.allowed = True
    try:
        for lang in ("ru", "kk"):
            example = suite["results"][lang][0]
            folder = BASELINE / "interactive-barge.audio" / lang
            question = next(
                r for r in example["inputs"] if r["file"] == "S079-in-2.wav"
            )
            cue = next(
                r
                for r in example["output"]
                if r.get("status") == "Читаю"
                and len(r["text"].split()) >= 4
                and r["planned_frames"] > 9 * N
            )
            stop = load(folder, question)
            ref = load(folder, cue)[: 9 * N]
            mic = np.zeros(80 * N, dtype="float32")
            mic[: 12 * N] = np.tile(ref[-4 * N :] * 0.45, 3)
            echo = voice.replay(lang, mic, ref, fixed=True, spoken=cue["text"])
            mic[16 * N : 16 * N + len(stop)] = stop
            result = voice.replay(lang, mic, ref, fixed=True, spoken=cue["text"])
            report["results"][lang] = {
                "S079": result,
                "echo_only": echo,
                "input_sha256": question["sha256"],
                "cue_sha256": cue["sha256"],
            }
            print(lang, report["results"][lang], flush=True)
            assert not echo["action"] and result["action"] == "pause"
            assert result["recovery"][-1]["label"] == question["input"]
        if full:
            controls = json.loads((EVIDENCE / "echo-controls.json").read_bytes())
            old = json.loads((EVIDENCE / "echo-vosk.json").read_bytes())
            for lang in ("ru", "kk"):
                rows = report["results"][lang]["replays"] = []
                for (item, mic, _, ref), prior in zip(
                    trials(lang), old["languages"][lang]["rows"], strict=True
                ):
                    assert (
                        item["mic_sha256"] == prior["mic_sha256"]
                        and item["reference_sha256"] == prior["reference_sha256"]
                    )
                    log = voice.replay(lang, mic, ref)
                    rows.append(
                        {**item, **log, "baseline": prior["current"]["triggered"]}
                    )
                rng = np.random.default_rng(SEED + 1)
                for row in controls["inputs"]:
                    if row["lang"] != lang:
                        continue
                    signal = load(EVIDENCE / "echo-controls", row)
                    for mode, ratio in (("dry", None), ("103", 0), ("room", 6)):
                        mic, _ = mix(ref, signal, mode, ratio, rng)
                        log = voice.replay(lang, mic, ref)
                        rows.append(
                            {
                                "group": "extra_stop"
                                if row["expected_stop"]
                                else "extra_negative",
                                "profile": mode,
                                "text": row["text"],
                                "source": row["input_wav"],
                                "mic_sha256": hashlib.sha256(mic.tobytes()).hexdigest(),
                                **log,
                            }
                        )
                summary = report["results"][lang]["summary"] = {}
                for group in sorted({r["group"] for r in rows}):
                    subset = [r for r in rows if r["group"] == group]
                    summary[group] = {
                        "n": len(subset),
                        "triggers": sum(bool(r["action"]) for r in subset),
                        "recovered": sum(
                            any(a["label"] for a in r["recovery"]) for r in subset
                        ),
                        "new_total": sum(
                            r.get("baseline") is False and bool(r["action"])
                            for r in subset
                        )
                        if not group.startswith("extra_")
                        else None,
                    }
                print(lang, summary, flush=True)
    finally:
        voice.close()
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload, encoding="utf8")
    if full:
        for language in report["results"].values():
            summary = language["summary"]
            for name in ("negative", "echo_only", "extra_negative"):
                if summary[name]["recovered"] or summary[name]["new_total"]:
                    raise AssertionError("Additional false activation on " + name)


if __name__ == "__main__":
    if "--replay" in sys.argv or "--barge" in sys.argv:
        cli = argparse.ArgumentParser(description=__doc__)
        mode = cli.add_mutually_exclusive_group(required=True)
        mode.add_argument("--replay", action="store_true")
        mode.add_argument("--barge", action="store_true")
        cli.add_argument("--output", type=Path)
        args = cli.parse_args()
        replay(args.replay, args.output)
    else:
        unittest.main()
