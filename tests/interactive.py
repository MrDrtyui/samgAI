"""Frozen interactive scenarios against production workers using a virtual PCM device only."""

import argparse
import hashlib
import json
import sys
import tempfile
import threading
import time
import wave
from collections import Counter, deque
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import acceptance as a
import session
import speech
from router import Router

RATE = speech.SAMPLE_RATE
BLOCK = RATE // 20
FLAGS = SimpleNamespace(input_overflow=False, output_underflow=False)


def wait_for(predicate, why, timeout=100):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            raise TimeoutError(why)
        time.sleep(0.01)


def require(ok, why):
    if not ok:
        raise AssertionError(why)


class Port:
    def __init__(self, run):
        self.active = True
        self.thread = threading.Thread(target=run, args=(self,), daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def abort(self):
        self.active = False

    def __exit__(self, *unused):
        self.abort()
        self.thread.join(3)
        require(not self.thread.is_alive(), "device thread")


class Device:
    """The only substitute. Sounddevice-shaped endpoint with accelerated 50 ms callbacks."""

    class CallbackAbort(Exception):
        pass

    class CallbackStop(Exception):
        pass

    def __init__(self, out, case):
        self.dir = out
        self.id = case
        self.audio = []
        self.streams = []
        self.pending = deque()
        self.in_count = 0
        self.deny = False
        self.speaking = None
        self.trigger = None
        self.reached = threading.Event()
        self.release = threading.Event()
        self.echo = []
        self.barge = None
        self.echo_sent = False
        self.command_sent = False
        self.errors = []

    def query_devices(self, device, kind):
        return {"default_samplerate": RATE}

    def InputStream(self, *, blocksize, callback, **kwargs):
        require(kwargs["samplerate"] == RATE and blocksize == BLOCK, "PCM rate")
        self.in_count += 1
        if self.deny:
            raise PermissionError("simulated microphone denial")
        barge = (
            self.barge is not None
            and self.speaking is not None
            and self.speaking["status"] == "Читаю"
            and self.trigger is None
        )
        pcm = (
            self.barge
            if barge
            else self.pending.popleft()
            if self.pending
            else np.zeros(0)
        )
        if barge:
            self.barge = None
        entry = {"frames": 0, "barge": barge, "peak": 0.0}
        digest = hashlib.sha256()
        self.streams.append(entry)

        def feed(stream):
            try:

                def push(frame):
                    callback(frame.reshape(-1, 1), len(frame), None, FLAGS)
                    digest.update(frame.astype("<f4", copy=False).tobytes())
                    entry["frames"] += len(frame)
                    entry["peak"] = max(entry["peak"], float(np.max(abs(frame))))
                    time.sleep(0.004)

                if barge:
                    if not self.reached.wait(8):
                        return
                    for frame in self.echo[-4:] * 3:
                        if not stream.active:
                            return
                        push(frame * 0.45)
                    self.echo_sent = True
                    if not stream.active:
                        return
                    self.command_sent = True
                padded = np.pad(
                    np.asarray(pcm, dtype="float32"), (4 * BLOCK, 40 * BLOCK)
                )
                pos = 0
                while stream.active:
                    if pos + blocksize <= len(padded):
                        push(padded[pos : pos + blocksize])
                    else:
                        push(np.zeros(blocksize, dtype="float32"))
                    pos += blocksize
            except self.CallbackAbort:
                self.errors.append("input overflow")
            except Exception as e:  # noqa: BLE001
                self.errors.append("input " + str(e))
            finally:
                entry["sha256"] = digest.hexdigest()

        return Port(feed)

    def OutputStream(self, *, callback, finished_callback, **kwargs):
        require(kwargs["samplerate"] == RATE, "PCM rate")
        context = self.speaking.copy() if self.speaking else None
        armed = (
            self.trigger is not None
            and context
            and context.get("planned_frames", 0) > 9 * BLOCK
            and self.trigger(context)
        )
        if armed:
            self.trigger = None

        def play(stream):
            frames = []
            outcome = "aborted"
            try:
                while stream.active:
                    block = np.zeros((BLOCK, 1), dtype="float32")
                    when = SimpleNamespace(currentTime=0, outputBufferDacTime=0)
                    try:
                        callback(block, BLOCK, when, FLAGS)
                    except self.CallbackStop:
                        frames.append(block[:, 0])
                        outcome = "complete"
                        break
                    except self.CallbackAbort:
                        break
                    frames.append(block[:, 0])
                    if armed and len(frames) == 9:
                        self.echo = frames[-4:]
                        self.reached.set()
                        end = time.monotonic() + 4
                        while stream.active and not self.release.wait(0.005):
                            if time.monotonic() > end:
                                break
                    time.sleep(0.003)
            except Exception as exc:  # noqa: BLE001
                self.errors.append("output " + str(exc))
            finally:
                try:
                    if frames:
                        data = np.concatenate(frames)
                        target = self.dir / (
                            self.id + "-out-" + str(len(self.audio) + 1) + ".wav"
                        )
                        with wave.open(str(target), "wb") as f:
                            f.setnchannels(1)
                            f.setsampwidth(2)
                            f.setframerate(RATE)
                            f.writeframes(
                                (np.clip(data, -1, 1) * 32767).astype("<i2").tobytes()
                            )
                        row = {
                            "file": target.name,
                            "sha256": a.hash_file(target),
                            "frames": len(data),
                            "outcome": outcome,
                            "speech": speech.speech_like(data),
                        }
                        if context:
                            row.update(context)
                        else:
                            row["tone_hz"] = int(
                                np.argmax(np.abs(np.fft.rfft(data, RATE)))
                            )
                        self.audio.append(row)
                finally:
                    finished_callback()

        return Port(play)


class TraceVoice(speech.Voice):
    """Record the real worker calls without changing the inputs, outputs or cancellation."""

    def _play(self, samples, sr, cancel, listen=None, spoken=""):
        if self.device.speaking is not None:
            # CallbackStop on the final frame leaves no time for an interruption.
            self.device.speaking["planned_frames"] = round(len(samples) * RATE / sr)
        return super()._play(samples, sr, cancel, listen, spoken)

    def speak(self, s, rate, cancel, out=None, lang="ru", speaker=None):
        if out is not None:
            return super().speak(s, rate, cancel, out, lang, speaker)
        self.device.speaking = {
            "text": s,
            "voice": self.tts_engine(lang),
            "lang": lang,
            "pos": self.ctrl.d.pos,
            "status": self.ctrl.status,
        }
        try:
            return super().speak(s, rate, cancel, out, lang, speaker)
        finally:
            self.device.speaking = None

    def transcribe(self, *args, **kwargs):
        result = super().transcribe(*args, **kwargs)
        self.heard.append({**vars(result), "confidence": float(result.confidence)})
        return result

    def _detect(self, samples, labels):
        label, score = super()._detect(samples, labels)
        self.detections.append(
            {"labels": sorted(labels), "label": label, "distance": float(score)}
        )
        return label, score

    def _recover_stop(self, backup):
        label = super()._recover_stop(backup)
        self.detections[-1].update(
            path="echo-stop", lost=backup.lost, accepted=bool(label)
        )
        return label


class Trial:
    def __init__(self, case, lang, index, voice, router, out, recordings=None):
        self.case, self.lang, self.id = case, lang, case["id"]
        self.steps = case[lang]
        self.events = []
        self.issues = []
        self.inputs = []
        self.out = out
        self.recordings = recordings or {}
        self.voice = voice
        self.device = bus = Device(out, self.id)
        d = session.Dialogue(index, demo=True, router=router)
        if case["precondition"] not in {"wake-on", "wake-off", "unselected"}:
            d.lang = lang
        voice.configure(wake=self.id == "S066", barge=self.id == "S079")
        voice.heard = []
        voice.detections = []
        voice.device = bus
        self.ctrl = voice.ctrl = session.Controller(d, voice, self.emit)
        self.router = router
        self.pcm = {}
        self.warnings = []
        voice.on_warning = self.warnings.append

    def emit(self, **event):
        event["elapsed_ms"] = a.elapsed(self.started)
        self.events.append(event)

    def prepare(self):
        for i, step in enumerate(self.steps):
            text = step["input"]
            if text.startswith("["):
                continue
            code = step.get("input_lang", step["voice"])
            path = self.out / f"{self.id}-in-{i + 1}.wav"
            reused = a.reuse_recording(
                self.recordings.get(path.name),
                path,
                text,
                self.voice.tts_engine(code),
                0,
            )
            if not reused:
                self.voice.speak(
                    text, 0, threading.Event(), out=path, lang=code, speaker=0
                )
            speech.check_audio(path)
            self.pcm[i] = speech.load_wav(path)
            self.inputs.append(
                {
                    "file": path.name,
                    "sha256": a.hash_file(path),
                    "lang": code,
                    "input": text,
                    "tts": self.voice.tts_engine(code),
                    "speaker": 0,
                    "reused": reused,
                }
            )

    def ready(self):
        wait_for(
            lambda: self.ctrl.status == session.READY and not self.ctrl.waking, "ready"
        )
        require(self.ctrl.audio.acquire(timeout=4), "audio still running")
        self.ctrl.audio.release()

    def last_read(self, start):
        readings = [e for e in self.events[start:] if e.get("status") == "Читаю"]
        require(readings, "no playback event")
        return readings[-1]

    def verify(self, i, start, rate=0):
        step = self.steps[i]
        row = self.last_read(start)
        self.issues.extend(
            f"step {i + 1} {e}"
            for e in a.inspect_step(step, self.ctrl.d, row["text"], rate)
        )
        if row["action"] not in step["actions"]:
            self.issues.append(f"emit {i + 1} " + str(row["action"]))
        if row["lang"] != step["voice"]:
            self.issues.append(f"emit language {i + 1}")

    def ask(self, i):
        start = len(self.events)
        count = len(self.device.audio)
        rate = self.ctrl.d.rate
        self.device.pending.append(self.pcm[i])
        self.ctrl.start()
        self.ready()
        self.verify(i, start, rate)
        self.check_capture(count, self.steps[i]["voice"])

    def check_capture(self, count, lang=None):
        data = self.device.audio[count:]
        require(
            [r.get("tone_hz") for r in data if "tone_hz" in r] == [880, 440],
            "ready/end tones",
        )
        if lang:
            require(
                any(
                    r["speech"] and r.get("lang") == lang and r.get("status") == "Читаю"
                    for r in data
                ),
                "voice " + lang,
            )

    def welcome(self):
        self.ctrl.start("приветствие")
        self.ready()
        text = self.last_read(0)["text"]
        require(
            all(v in text for v in ("Қазақша", "Русский", "1", "2")),
            "language instructions",
        )
        voices = [r["lang"] for r in self.device.audio if r["speech"]]
        require(
            voices and voices[0] == "kk" and voices[-1] == "ru",
            "missing invitation voice",
        )
        if self.id == "S068":
            self.ask(0)
            return
        self.device.pending.append(self.pcm[0])
        start = len(self.events)
        count = len(self.device.audio)
        if self.id == "S066":
            require("Самғау" in text and "Самгау" in text, "no listening notice")
            self.ctrl.tick()
            self.ready()
            require(self.device.in_count >= 2, "wake did not open recording")
        else:
            self.ctrl.tick()
            time.sleep(0.1)
            require(
                self.device.in_count == 0 and not self.ctrl.waking,
                "idle microphone open",
            )
            # The spoken name must have expired before the user opens the microphone.
            require(len(self.device.pending) == 1, "idle input consumed")
            self.device.pending.clear()
            self.ctrl.start()
            self.ready()
            require(
                self.device.in_count == 1 and not self.voice.heard, "manual recording"
            )
        require(
            any(
                e.get("status") in ("Слушаю", "Тыңдап тұрмын")
                for e in self.events[start:]
            ),
            "not listening",
        )
        self.check_capture(count)

    def interrupt(self):
        ctrl, bus = self.ctrl, self.device
        if self.id == "S064":
            trigger = lambda row: row["pos"] == 1
        elif self.id == "S073":
            trigger = lambda row: row["text"].strip().startswith("2.")
        else:
            # A heading such as "1-бап." can finish before there is enough
            # returned PCM for the echo test. Interrupt a spoken clause instead.
            trigger = lambda row: len(row["text"].split()) >= 4
        bus.trigger = lambda row: row["status"] == "Читаю" and trigger(row)
        if self.id == "S079":
            bus.barge = self.pcm[1]
        bus.pending.append(self.pcm[0])
        ctrl.start()
        token = ctrl.cancel
        wait_for(
            lambda: bus.reached.is_set() or ctrl.status == session.READY, "playback cue"
        )
        require(bus.reached.is_set(), "target fragment not reached")
        self.verify(0, 0)
        start = len(self.events)
        position = ctrl.d.pos
        if self.id == "S079":
            try:
                wait_for(
                    lambda: token.is_set() or ctrl.status == session.READY,
                    "voice interrupt",
                    12,
                )
            finally:
                bus.release.set()
            require(bus.echo_sent and bus.command_sent, "interrupted by own playback")
            stop_words = {"стоп", "тоқта", "тоқтаңыз", "пауза", "кідіріс", "остановись"}
            recognized = {
                a.compact(r["label"])
                for r in self.voice.detections
                if r.get("accepted", True)
            }
            recognized.update(a.compact(r["text"]) for r in self.voice.heard)
            require(stop_words & recognized, "stop command not recognized")
        elif self.id == "S077":
            ctrl.start("esc")
        else:
            bus.pending.append(self.pcm[2 if self.id == "S076" else 1])
            ctrl.start()
        bus.release.set()
        self.ready()
        require(token.is_set(), "original audio not cancelled")
        aborted = [
            j
            for j, r in enumerate(bus.audio)
            if r["outcome"] == "aborted" and r["speech"]
        ]
        require(aborted, "no interrupted PCM")
        old = bus.audio[aborted[-1]]
        require(
            all(r.get("text") != old["text"] for r in bus.audio[aborted[-1] + 1 :]),
            "stale output",
        )
        if self.id == "S077":
            require(
                any(
                    e.get("status") == session.READY and e.get("text")
                    for e in self.events[start:]
                ),
                "cancel not acknowledged",
            )
        elif self.id == "S076":
            self.check_capture(aborted[-1] + 1, self.lang)
            self.verify(2, start)
        elif self.id == "S079":
            require(
                ctrl.d.action == "pause",
                "barge-in opened microphone without pause action",
            )
        else:
            self.verify(1, start)
            require(ctrl.d.pos == position, "lost position on pause")
            remaining = ctrl.d.parts[position:]
            for i in range(2, len(self.steps)):
                self.ask(i)
            if self.id == "S073":
                require(
                    self.last_read(0)["text"].splitlines() == remaining,
                    "missing or repeated clause",
                )
                require(ctrl.d.pos == len(ctrl.d.parts), "reading stopped early")

    def exercise(self):
        ctrl, bus = self.ctrl, self.device
        if self.id in {"S066", "S067", "S068"}:
            self.welcome()
        elif self.id in {"S064", "S073", "S076", "S077", "S079"}:
            self.interrupt()
        elif self.id == "S078":
            ctrl.start("помощь")
            self.ready()
            self.verify(0, 0)
            text = self.last_read(0)["text"].casefold()
            require(
                ("пробел" if self.lang == "ru" else "бос орын") in text, "missing key"
            )
        elif self.id in {"S095", "S096"}:
            bus.deny = self.id == "S096"
            ctrl.start()
            self.ready()
            text = self.last_read(0)["text"].casefold()
            word = "f10" if bus.deny else ("повтор" if self.lang == "ru" else "қайтал")
            require(
                word in text and not ctrl.d.last.source and not self.voice.heard,
                "wrong recovery",
            )
        elif self.id in {"S099", "S100"}:
            self.ask(0)
            source = ctrl.d.last.source
            ctrl.t -= 121
            ctrl.tick()
            self.ready()
            require(ctrl.warn and "Enter" in self.last_read(0)["text"], "idle warning")
            if self.id == "S099":
                ctrl.t -= 31
                ctrl.tick()
                self.ready()
                d = ctrl.d
                require(
                    d.action == "finish"
                    and not any(
                        (
                            d.parts,
                            d.last.text,
                            d.last.source,
                            d.context,
                            d.lang,
                            d.pos,
                            d.rate,
                            d.item,
                        )
                    ),
                    "session retained",
                )
                require(
                    not bus.pending and not self.voice._process.busy, "audio retained"
                )
            else:
                ctrl.start("приветствие")
                self.ready()
                require(
                    not ctrl.warn
                    and ctrl.d.lang == self.lang
                    and ctrl.d.last.source == source,
                    "extension lost context",
                )
                self.ask(2)
        else:
            raise ValueError("Unhandled case " + self.id)

    def run(self):
        started = self.started = time.perf_counter()
        self.router.trace.clear()
        try:
            self.prepare()
            self.exercise()
            require(not self.device.errors, "PCM stream")
            require(not self.warnings, "device warning")
            require(not any(e.get("error") for e in self.events), "controller error")
            require(
                any(
                    r["speech"] and r.get("lang") == self.lang
                    for r in self.device.audio
                ),
                "no speech",
            )
            if self.id in {"S064", "S073", "S076", "S077", "S079", "S099", "S100"}:
                require(self.router.trace, "LLM not called")
        except Exception as e:  # noqa: BLE001
            self.issues.append(type(e).__name__ + ": " + str(e))
        finally:
            if self.ctrl.status != session.READY:
                self.ctrl.start("esc")
            self.ctrl.cancel.set()
            self.device.release.set()
            self.voice.stop()
            self.ready()
        return {
            "id": self.id,
            "status": "FAIL" if self.issues else "PASS",
            "errors": self.issues,
            "events": self.events,
            "output": self.device.audio,
            "inputs": self.inputs,
            "input_openings": self.device.in_count,
            "mic_streams": self.device.streams,
            "echo_sent": self.device.echo_sent,
            "barge_sent": self.device.command_sent,
            "device_errors": self.device.errors,
            "heard": self.voice.heard,
            "detections": self.voice.detections,
            "warnings": self.warnings,
            "llm": list(self.router.trace),
            "virtual_elapsed_ms": a.elapsed(started),
        }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--only")
    p.add_argument("--lang", choices=("ru", "kk"))
    p.add_argument("--resume", action="store_true")
    p.add_argument("--reuse-inputs", type=Path)
    args = p.parse_args()
    digest, cases = a.load_cases()
    selected = {case["id"]: case for case in cases if case["layer"] == "interactive"}
    require(len(selected) == 13, "unexpected scenario count")
    subset = args.only.split(",") if args.only else list(selected)
    if len(set(subset)) != len(subset) or any(key not in selected for key in subset):
        p.error("Check the list of interactive scenarios")
    langs = [args.lang] if args.lang else ["ru", "kk"]
    dest = args.output
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not args.resume:
        p.error("Use a new protocol or --resume")
    files = a.fingerprints(
        SimpleNamespace(llm=True, encoder=a.ROOT / "models/semantic", wav=True)
    )
    files["tests/interactive.py"] = a.hash_file(Path(__file__))
    files["voice_activation.py"] = a.hash_file(a.ROOT / "voice_activation.py")
    if (a.ROOT / "voice_echo.py").is_file():
        files["voice_echo.py"] = a.hash_file(a.ROOT / "voice_echo.py")
    files["models/activation/templates.npz"] = a.hash_file(
        a.ROOT / "models/activation/templates.npz"
    )
    meta = {
        "sha256": digest,
        "files": files,
        "level": "virtual callback PCM",
        "physical": "NOT_RUN",
        "origin": "synthetic",
        "accelerated": True,
        "subset": subset,
        "langs": langs,
    }
    recordings = {lang: {} for lang in langs}
    if args.reuse_inputs:
        source = args.reuse_inputs
        require(source.resolve() != dest.resolve(), "Different input protocol required")
        old = json.loads(source.read_bytes())
        before = old["metadata"]
        require(
            before["sha256"] == digest
            and before["origin"] == "synthetic"
            and before["level"] == meta["level"],
            "Only controlled S079 inputs",
        )
        require(
            all(
                before["files"].get(k) == v
                for k, v in files.items()
                if k.startswith("models/tts-") or k == "pronunciation.json"
            ),
            "Changed TTS",
        )
        meta["fixture_protocol_sha256"] = a.hash_file(source)
        for lang in langs:
            for entry in old["results"].get(lang, []):
                for row in entry["inputs"]:
                    f = row["file"]
                    require(Path(f).name == f, "Invalid WAV name")
                    recordings[lang][f] = (
                        source.with_suffix(".audio") / lang / f,
                        row["input"],
                        row["tts"],
                        row["speaker"],
                        row["sha256"],
                    )
    report = {"metadata": meta, "results": {l: [] for l in langs}, "summary": {}}
    if dest.exists():
        report = json.loads(dest.read_bytes())
        require(report["metadata"] == meta, "Changed protocol")

    def save():
        temp = dest.with_suffix(".tmp")
        temp.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
        temp.replace(dest)

    router = a.TraceRouter(Router(a.ROOT / "models", timeout=90))
    voice = TraceVoice(a.ROOT)
    voice.allowed = True
    enc = a.engine.Encoder(a.ROOT / "models/semantic")
    snapshots = {}
    saved = sys.modules.get("sounddevice")
    try:
        for l in langs:
            out = dest.with_suffix(".audio") / l
            out.mkdir(parents=True, exist_ok=True)
            previous = {r["id"]: r for r in report["results"][l]}
            for key in subset:
                old = previous.get(key)
                if (
                    old
                    and old["status"] == "PASS"
                    and all(
                        (out / f["file"]).is_file()
                        and a.hash_file(out / f["file"]) == f["sha256"]
                        for f in old["inputs"] + old["output"]
                    )
                ):
                    continue
                with tempfile.TemporaryDirectory() as td:
                    ix = a.fixture("demo", Path(td), enc, snapshots)
                    trial = Trial(
                        selected[key], l, ix, voice, router, out, recordings[l]
                    )
                    sys.modules["sounddevice"] = trial.device
                    result = trial.run()
                    print(l, key, result["status"], result["errors"], flush=True)
                    previous[key] = result
                    report["results"][l] = list(previous.values())
                    state = Counter(r["status"] for r in previous.values())
                    report["summary"][l] = {s: state[s] for s in a.STATES}
                    save()
    finally:
        if saved is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = saved
        voice.close()
        router.close()
    print(report["summary"])
    if any(s["FAIL"] for s in report["summary"].values()):
        return 1
    return 2 if args.only or args.lang else 0


if __name__ == "__main__":
    raise SystemExit(main())
