"""Offline bilingual speech. Visitor audio stays in memory and anonymous pipes."""

import atexit
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from voice_models import VOICES
from voice_text import pronounce
from voice_worker import (
    ENGINE as ENGINE,
    SAMPLE_RATE,
    normalized,
    read_packet,
    send_packet,
    worker,
)

WIN = sys.platform == "win32"
_STOP_WORDS = {"стоп", "остановись", "пауза", "тоқта", "тоқтаңыз", "кідіріс"}
_WAKE_WORDS = {"самгау", "самғау"}
_MIC_CONFIDENCE = 0.38
LANGUAGES = {
    "ru": dict(locale="ru-KZ", whisper="ru", piper="ru_RU", vosk="ru"),
    "kk": dict(locale="kk-KZ", whisper="kk", piper="kk_KZ", vosk="kz"),
}


@dataclass(frozen=True)
class Recognition:
    text: str
    lang: str | None
    engine: str
    confidence: float = 0
    uncertain_number: bool = False


def resample(values, rate, target=SAMPLE_RATE):
    import numpy as np

    if rate == target:
        return values
    n = int(round(len(values) * target / rate))
    return np.interp(
        np.arange(n) * rate / target, np.arange(len(values)), values
    ).astype("float32")


def load_wav(path):
    import numpy as np

    with wave.open(str(path)) as reader:
        sr, count, ch = (
            reader.getframerate(),
            reader.getnframes(),
            reader.getnchannels(),
        )
        if not 8000 <= sr <= 192000 or reader.getsampwidth() != 2 or not 1 <= ch <= 2:
            raise ValueError("WAV PCM16 mono/stereo")
        if not 0 < count <= 600 * sr:
            raise ValueError("WAV duration")
        data = np.frombuffer(reader.readframes(count), dtype="<i2")
        if data.size != count * ch:
            raise ValueError("Truncated WAV")
        mono = data.reshape(-1, ch).mean(axis=1, dtype="float32") / 32768
        return resample(mono, sr)


def speech_like(samples):
    """Reject silence, steady tones (including activation tones) and very short clips."""
    import numpy as np

    if len(samples) < SAMPLE_RATE * 0.14 or not np.isfinite(samples).all():
        return False
    data = samples[: len(samples) // 400 * 400].reshape(-1, 400)
    frames = data[np.mean(data * data, axis=1) > 0.003**2]
    if len(frames) < 4:
        return False
    power = np.abs(np.fft.rfft(frames * np.hanning(400))) ** 2
    # A Hann-windowed sine has almost all of its power in 3 bins.
    peaks = np.partition(power, -3, axis=1)[:, -3:].sum(axis=1)
    return bool((peaks < power.sum(axis=1) * 0.975).sum() >= 3)


def check_audio(path):
    pcm = load_wav(path)
    if not speech_like(pcm):
        raise ValueError("WAV: silence or tone")
    return len(pcm) / SAMPLE_RATE


def _segments(text, limit=240):
    for sentence in re.split(r"(?<=[.?!;])\s+|\n+", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        while len(sentence) > limit:
            end = sentence.rfind(" ", 0, limit)
            if end < 1:
                end = limit
            yield sentence[:end]
            sentence = sentence[end:].lstrip()
        if sentence:
            yield sentence


class Gate:
    # 50 ms frames. Static noise cannot close the gate as a valid question.
    def __init__(self, silence=30, first=120, maximum=400):
        self.n = self.last = self.count = self.peak = 0
        self.low = 1
        self.silence = silence
        self.first = first
        self.maximum = maximum

    def add(self, rms):
        self.n += 1
        self.low = min(self.low, rms)
        self.peak = max(self.peak, rms)
        if rms > max(0.009, self.low * 1.6):
            self.last = self.n
            self.count += 1
        return self.n >= self.maximum or (
            self.n >= self.first
            if not self.last
            else self.n - self.last >= self.silence
        )

    def valid(self):
        return self.count >= 4 and self.peak > max(0.012, self.low * 1.6)


class _Process:
    """One model worker per application. A timeout terminates the active native call."""

    def __init__(self, root):
        self.root = root
        self.proc = None
        self.serial = threading.Lock()
        self.guard = threading.Lock()
        self.busy = False
        atexit.register(self.close)

    def _spawn(self):
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--voice-worker"]
        elif WIN and (Path(__file__).resolve().parent / "runtime/python.exe").is_file():
            # As in the installed application, install the offline audit hook
            # before loading the worker. The embedded interpreter ignores env.
            cmd = [
                sys.executable, "-IB", "-X", "utf8",
                str(Path(__file__).resolve().with_name("app.py")), "--voice-worker",
            ]
        else:
            cmd = [
                sys.executable,
                "-B",
                str(Path(__file__).resolve()),
                "--voice-worker",
                str(self.root),
            ]
        return subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000 if WIN else 0,
            env=dict(
                os.environ,
                HF_HUB_OFFLINE="1",
                TRANSFORMERS_OFFLINE="1",
                HF_HUB_DISABLE_TELEMETRY="1",
                PYTHONDONTWRITEBYTECODE="1",
            ),
        )

    def stop(self):
        with self.guard:
            if self.busy and self.proc and self.proc.poll() is None:
                self.proc.kill()

    def close(self):
        with self.guard:
            p = self.proc
            self.proc = None
            if p and p.poll() is None:
                p.kill()
        if p:
            p.wait(timeout=3)
            p.stdin.close()
            p.stdout.close()

    def request(self, packet, cancel, data=b"", timeout=45):
        with self.serial:
            if cancel.is_set():
                raise InterruptedError()
            if self.proc and self.proc.poll() is not None:
                self.close()
            with self.guard:
                if self.proc is None:
                    self.proc = self._spawn()
                proc = self.proc
                self.busy = True
            response = queue.Queue(maxsize=1)

            def exchange():
                try:
                    send_packet(proc.stdin, packet, data)
                    response.put(read_packet(proc.stdout))
                except (ValueError, OSError, EOFError):
                    response.put(({"error": "communication"}, b""))

            threading.Thread(target=exchange, daemon=True).start()
            deadline = time.monotonic() + timeout
            try:
                while not cancel.is_set():
                    if time.monotonic() > deadline:
                        self.close()
                        raise TimeoutError(packet["op"])
                    try:
                        meta, payload = response.get(timeout=0.04)
                    except queue.Empty:
                        continue
                    if cancel.is_set():
                        break
                    if "error" in meta:
                        raise RuntimeError(packet["op"] + ": " + meta["error"])
                    return meta, payload
                self.close()
                raise InterruptedError()
            finally:
                with self.guard:
                    self.busy = False


def echo(mic, playback):
    """Compare microphone with up to 300 ms of recent headset output over all lags."""
    import numpy as np

    n = len(mic)
    if n == 0 or len(playback) < n:
        return False
    energy = float(mic @ mic)
    if energy < 1e-6:
        return False
    x = playback[-n - 4800 :]
    power = np.cumsum(np.r_[0.0, x.astype("float64") ** 2])
    local = power[n:] - power[:-n]
    match = np.correlate(x, mic, mode="valid")
    return bool(np.any(match**2 > 0.32**2 * energy * np.maximum(local, 1e-7)))


class Voice:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.dictionary = json.loads(
            (self.root / "pronunciation.json").read_text("utf8")
        )
        self.allowed = False
        self.engine = "giga-vosk"
        self._process = _Process(self.root)
        self.on_interrupt = None
        self.on_pause = None
        self.on_warning = None
        self.detector = None
        self.hints = {"ru": "", "kk": ""}
        self.configure()
        self.first_output = None

    def stop(self):
        self._process.stop()

    def close(self):
        self._process.close()
        self.barge_unavailable = False

    def devices(self):
        import sounddevice as sd

        devices = list(sd.query_devices())
        return {
            kind: [
                dict(id=i, name=d["name"])
                for i, d in enumerate(devices)
                if d["max_" + kind + "_channels"] > 0
            ]
            for kind in ("input", "output")
        }

    def configure(self, input_id=None, output_id=None, wake=False, barge=True):
        self.input_id = None if input_id in (None, "", -1, "-1") else int(input_id)
        self.output_id = None if output_id in (None, "", -1, "-1") else int(output_id)
        self.wake_enabled = bool(wake)
        self.barge = bool(barge)
        self.barge_unavailable = False

    def tts_engine(self, lang):
        return VOICES[lang]

    def _detect(self, samples, labels):
        from voice_activation import Detector

        path = self.root / "models/activation/templates.npz"
        if not path.is_file():
            return "", 1.0
        if self.detector is None:
            self.detector = Detector(path)
        return self.detector.match(samples, labels)

    def transcribe(self, samples, lang="ru", cancel=None, engine=None, hints=None,
                   command=False):
        engine = engine or self.engine
        import numpy as np

        if not self.allowed:
            raise LookupError("ASR")
        cancel = cancel or threading.Event()
        if lang not in (None, "ru", "kk"):
            raise ValueError("locale")
        pcm = np.asarray(samples, dtype="<f4")
        if pcm.ndim != 1 or len(pcm) > SAMPLE_RATE * 30:
            raise ValueError("ASR expects mono 16 kHz, max 30 s")
        if not speech_like(pcm):
            return Recognition("", lang, engine)
        if lang is None:
            label, distance = self._detect(pcm, {"Русский", "Қазақша"})
            if label:
                return Recognition(
                    label,
                    "ru" if label == "Русский" else "kk",
                    "MFCC-DTW",
                    1 - distance,
                )
        if hints is None:
            hints = self.hints.get(lang, "")
        meta, _ = self._process.request(
            dict(op="asr", lang=lang, engine=engine, hints=hints[:250]),
            cancel,
            pcm.tobytes(),
            timeout=60,
        )
        if lang and engine in ("vosk", "giga-vosk") and len(pcm) <= 4 * SAMPLE_RATE:
            from voice_activation import CONTROLS
            from voice_worker import _negated, numeric, switch

            # Only consider the entire utterance. A number or negation takes
            # precedence over an acoustically similar keyword.
            words = normalized(meta["text"])
            if (
                not meta["uncertain_number"]
                and meta.get("engine") != "giga-vosk/conflict"
                # An interruption already had a dedicated keyword pass. Do not
                # let a second, broader matcher erase the primary ASR result.
                and (not command or not words and not meta["confidence"])
                and not _negated(words)
                and not numeric(words)
                and not switch(words)
                and not re.search(
                    r"\b(?:не|нет|жоқ|емес|қажет емес|как|почему|зачем|где|кім|неге|қалай)\b|меңіз|маңыз|паңыз|пеңіз",
                    words,
                )
            ):
                label, distance = self._detect(
                    pcm, set(CONTROLS["ru"] + CONTROLS["kk"])
                )
                if label:
                    target = "kk" if label in CONTROLS["kk"] else "ru"
                    if target == lang or switch(label) == target:
                        return Recognition(label, target, "MFCC-DTW", 1 - distance)
        return Recognition(**meta)

    def recognize(self, samples, lang="ru", cancel=None, command=False):
        if not command:
            return self.transcribe(samples, lang, cancel).text
        result = self.transcribe(samples, lang, cancel, command=True)
        # None vetoes the capture, including backup. Empty text with no
        # decision is distinct: a masked word can still be recovered by DTW.
        if result.uncertain_number or result.engine == "giga-vosk/conflict":
            return None
        text = normalized(result.text)
        # A single letter (often from a clipped leading or trailing syllable)
        # cannot itself be a wake or stop command. Leave it to the stricter
        # acoustic backup; digits and negation are independently vetoed below.
        if len(text) > 1 and not _MIC_CONFIDENCE <= result.confidence <= 1:
            return None
        if len(text) > 1 and text not in _STOP_WORDS | _WAKE_WORDS:
            return None
        return result.text

    def speak(self, s, rate, cancel, out=None, lang="ru", speaker=None):
        import numpy as np

        if cancel.is_set():
            return
        if not self.allowed:
            raise LookupError("TTS")
        spoken = pronounce(s, self.dictionary, lang)
        data = []
        self.first_output = None
        for part in _segments(spoken):
            if cancel.is_set():
                return
            meta, raw = self._process.request(
                dict(op="tts", text=part, rate=rate, lang=lang, speaker=speaker), cancel
            )
            samples = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768
            if not len(samples) or np.max(np.abs(samples)) < 0.002:
                raise RuntimeError("Piper PCM")
            sr = meta["sr"]
            if out:
                data.append(raw)
            else:
                self._play(
                    samples,
                    sr,
                    cancel,
                    lang
                    if self.barge and not self.barge_unavailable and self.on_interrupt
                    else None,
                    part,
                )
        # Files are produced only on the development machine for controlled test inputs.
        if out and data and not cancel.is_set():
            with wave.open(str(out), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(sr)
                wav.writeframes((b"\0\0" * round(sr * 0.14)).join(data))

    def emergency(self, lang, cancel):
        pcm = load_wav(self.root / "models" / ("tts-" + lang) / "emergency.wav")
        self._play(pcm, SAMPLE_RATE, cancel)

    def _tone(self, frequency, cancel):
        import numpy as np

        t = np.arange(2400) / SAMPLE_RATE
        self._play(
            (0.16 * np.sin(2 * np.pi * frequency * t) * np.hanning(len(t))).astype(
                "float32"
            ),
            SAMPLE_RATE,
            cancel,
        )

    def _recover_stop(self, backup):
        return backup.match(self._detect)

    def _interrupt(self, stopped, cancel, reference, current, lang, spoken):
        class Combined:
            def is_set(self):
                return stopped.is_set() or cancel.is_set()

        from voice_worker import _control, _negated, numeric, switch

        commands = _STOP_WORDS | _WAKE_WORDS
        while not Combined().is_set():
            samples = self._capture(
                threading.Event(), Combined(), lambda: None, (reference, current)
            )
            if samples is None or Combined().is_set():
                continue
            backup = None
            if isinstance(samples, tuple):
                samples, backup = samples
            heard = ""
            if samples is not None:
                label, _ = self._detect(samples, {"Стоп", "Тоқта", "Самғау", "Самгау"})
                primary = label or self.recognize(samples, lang, Combined(), True)
                if primary is None:
                    del samples, backup
                    continue
                heard = normalized(primary)
            # Never transcribe echo-cancelled audio. Only an absent result or
            # an isolated, undecided fragment permits the strict backup pass.
            if (
                backup and heard not in commands and not Combined().is_set()
                and len(heard.split()) <= 1
                and not (_negated(heard) or numeric(heard) or switch(heard)
                         or _control(heard, lang))
            ):
                heard = normalized(self._recover_stop(backup))
            del samples, backup
            if heard in commands and heard not in normalized(spoken).split():
                if not Combined().is_set():
                    if heard in _STOP_WORDS and self.on_pause:
                        self.on_pause()
                    else:
                        self.on_interrupt()
                return

    def _play(self, samples, sr, cancel, listen=None, spoken=""):
        import numpy as np
        import sounddevice as sd

        if cancel.is_set():
            return
        out_rate = int(sd.query_devices(self.output_id, "output")["default_samplerate"])
        audio = resample(samples, sr, out_rate)
        current = [0]
        done = threading.Event()
        errors = []

        def write(buf, frames, when, flags):
            pos = current[0]
            chunk = audio[pos : pos + frames]
            buf.fill(0)
            if cancel.is_set():
                raise sd.CallbackAbort
            if flags.output_underflow and pos:
                errors.append(OSError("output underflow"))
                raise sd.CallbackAbort
            if spoken and self.first_output is None:
                audible = np.flatnonzero(np.abs(chunk) > 0.003)
                if len(audible):
                    self.first_output = (
                        time.perf_counter()
                        + when.outputBufferDacTime
                        - when.currentTime
                        + audible[0] / out_rate
                    )
            buf[: len(chunk), 0] = chunk
            current[0] += len(chunk)
            if current[0] >= len(audio):
                raise sd.CallbackStop

        def watch():
            try:
                ref = resample(samples, sr)
                self._interrupt(
                    done,
                    cancel,
                    ref,
                    lambda: int(current[0] * SAMPLE_RATE / out_rate),
                    listen,
                    spoken,
                )
            except InterruptedError:
                pass
            except Exception:
                # Losing the microphone must not silence the user instructions.
                if not done.is_set() and not cancel.is_set():
                    self.barge_unavailable = True
                    if self.on_warning:
                        self.on_warning(listen)

        monitor = None
        with sd.OutputStream(
            device=self.output_id,
            channels=1,
            samplerate=out_rate,
            dtype="float32",
            callback=write,
            finished_callback=done.set,
        ) as stream:
            if listen:
                monitor = threading.Thread(target=watch, daemon=True)
                monitor.start()
            deadline = time.monotonic() + len(audio) / out_rate + 4
            try:
                while not done.wait(0.02):
                    if cancel.is_set() or errors:
                        stream.abort()
                        break
                    if time.monotonic() > deadline:
                        stream.abort()
                        raise TimeoutError("audio output")
            finally:
                done.set()
                if monitor and monitor is not threading.current_thread():
                    monitor.join(timeout=1)
        if errors and not cancel.is_set():
            raise errors[0]

    def _capture(self, stop, cancel, started, echo_ref=None):
        import numpy as np
        import sounddevice as sd

        rate = int(sd.query_devices(self.input_id, "input")["default_samplerate"])
        block = round(rate * 0.05)
        gate = Gate(7, 80, 120) if echo_ref else Gate()
        backup = None
        if echo_ref:
            from voice_echo import StopRecovery

            backup = StopRecovery(Gate(7, 80, 120))
        tail = 0
        chunks = []
        lead = deque(maxlen=5)
        frames = queue.Queue(maxsize=40)
        lost = threading.Event()

        def read(data, size, when, flags):
            if flags.input_overflow or frames.full():
                lost.set()
                raise sd.CallbackAbort
            frames.put_nowait(data[:, 0].copy())

        with sd.InputStream(
            device=self.input_id,
            samplerate=rate,
            channels=1,
            dtype="float32",
            blocksize=block,
            callback=read,
        ) as stream:
            started()
            while not cancel.is_set() and not stop.is_set():
                if lost.is_set() or not stream.active:
                    raise OSError("audio input")
                try:
                    frame = resample(frames.get(timeout=0.5), rate)
                except queue.Empty as exc:
                    raise TimeoutError("microphone") from exc
                if echo_ref:
                    reference, current = echo_ref
                    playback = reference[: current()]
                    blocked = echo(frame, playback)
                    backup.feed(frame, playback, blocked)
                    if tail:
                        # The normal capture ended. Wait at most one silence
                        # window for a masked ending, without changing its PCM.
                        tail -= 1
                        if backup.done or not tail:
                            break
                        continue
                    if blocked:
                        frame.fill(0)
                rms = float(np.sqrt(np.mean(frame * frame)))
                end = gate.add(rms)
                (chunks if gate.last else lead).append(frame)
                if end:
                    if backup and not backup.done and backup.eligible():
                        tail = gate.silence
                        continue
                    break
                if backup and backup.done and backup.eligible() and not gate.last:
                    break
        if not cancel.is_set():
            primary = np.concatenate([*lead, *chunks]) if gate.valid() else None
            if backup and backup.done and backup.eligible():
                return primary, backup
            return primary

    def record(self, stop, cancel, state, lang="ru"):
        if not self.allowed:
            raise LookupError("ASR")
        self._tone(880, cancel)
        if cancel.wait(0.13):
            return
        samples = self._capture(
            stop, cancel, lambda: state("Тыңдап тұрмын" if lang == "kk" else "Слушаю")
        )
        if not cancel.is_set():
            self._tone(440, cancel)
            return samples

    def wake(self, cancel):
        if not self.wake_enabled or not self.allowed:
            return False
        samples = self._capture(threading.Event(), cancel, lambda: None)
        if cancel.is_set() or samples is None:
            return False
        label, _ = self._detect(samples, {"Самғау", "Самгау"})
        text = normalized(label or self.recognize(samples, None, cancel, True) or "")
        return text in _WAKE_WORDS and not cancel.is_set()

    def diagnose(self, cancel, state):
        import sounddevice as sd

        for kind, device in (("input", self.input_id), ("output", self.output_id)):
            sr = sd.query_devices(device, kind)["default_samplerate"]
            getattr(sd, f"check_{kind}_settings")(
                channels=1, samplerate=sr, device=device
            )
        for lang, text, command in [
            ("kk", "Тексеру. № 123 учаске. Дыбыстан кейін көмек деп айтыңыз.", "көмек"),
            ("ru", "Проверка. Участок № 123. После сигнала скажите помощь.", "помощь"),
        ]:
            state(text)
            self.speak(text, 0, cancel, lang=lang)
            samples = self.record(threading.Event(), cancel, state, lang)
            result = self.transcribe(samples, lang, cancel) if samples is not None else None
            if (
                cancel.is_set() or result is None or result.lang != lang
                or result.uncertain_number or result.engine == "giga-vosk/conflict"
                or not _MIC_CONFIDENCE <= result.confidence <= 1
                or normalized(result.text) != command
            ):
                raise ValueError(
                    "Микрофон немесе тану қатесі / Проверьте микрофон и распознавание "
                    + lang
                )
        return True


if __name__ == "__main__" and "--voice-worker" in sys.argv:
    worker(Path(sys.argv[2]))
