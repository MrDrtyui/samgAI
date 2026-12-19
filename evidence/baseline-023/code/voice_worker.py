"""Model process. No socket, no inherited console, no visitor data on disk."""

import json
import os
import re
import struct
import sys
from pathlib import Path

from engine import NUM, normalize
from voice_models import VOICES
from voice_text import HUNDREDS, TEENS, TENS, UNITS

SAMPLE_RATE = 16000
DIGITS = set(UNITS["ru"] + UNITS["kk"] + TENS["ru"] + TENS["kk"] + TEENS + HUNDREDS)
DIGITS.update(NUM)
DIGITS.update("жүз мың тысяча тысячи тысяч тысячу мыңыншы одиннадцатый".split())
ENGINE = "faster-whisper-small"


def numeric(word):
    return bool(re.search(r"\d", word)) or any(
        w in DIGITS for w in re.findall(r"\w+", word.lower())
    )


def normalized(text):
    return " ".join(re.findall(r"[\w]+", text.lower()))


def switch(text):
    words = normalized(text)
    if re.fullmatch(
        r"(?:пожалуйста )?(?:(?:ответь|отвечай|давай|говори|продолжай|продолжи|перейди) )?(?:по русски|на русском(?: языке)?|русский(?: язык)?)",
        words,
    ):
        return "ru"
    if re.fullmatch(
        r"қазақ(?:ша| тілінде)(?: жауап)?(?: беріңіз| бер| сөйлеңіз| жалғастыр(?:ыңыз)?)?(?:шы|ші)?",
        words,
    ):
        return "kk"


def send_packet(stream, metadata, data=b""):
    body = json.dumps(metadata, ensure_ascii=False).encode("utf8")
    stream.write(struct.pack("<II", len(body), len(data)))
    stream.write(body)
    stream.write(data)
    stream.flush()


def read_packet(stream):
    header = stream.read(8)
    if len(header) != 8:
        raise EOFError
    n, count = struct.unpack("<II", header)
    if n > 32768 or count > 16_000_000:
        raise ValueError("invalid packet")
    meta = json.loads(stream.read(n))
    data = stream.read(count)
    if count != len(data):
        raise EOFError
    return meta, data


def recognition(lang, text, words, engine):
    # Treat the least certain part of a spoken number as decisive.
    level = min((p for _, p in words), default=0.0)
    pronoun = (
        lang == "ru"
        and normalized(text).split().count("он") == 1
        and "он" in normalize(text, lang).split()
    )

    def countable(w):
        token = re.sub(r"[^\w]+", "", w).lower()
        if pronoun and token == "он":
            return False
        return numeric(w) or bool(re.search(r"\d", normalize(w, lang)))

    # A high probability for a unit does not exclude a dropped tens word:
    # "сорок пять" can become a low-confidence non-number followed by "пять".
    # Reject fragmentary neighbours as well, including after the last number.
    uncertain = any(
        countable(w)
        and (
            p < 0.63
            or (i > 0 and words[i - 1][1] < 0.35)
            or (i + 1 < len(words) and words[i + 1][1] < 0.35)
        )
        for i, (w, p) in enumerate(words)
    )
    if numeric(text) and not words:
        uncertain = True
    return dict(
        lang=lang,
        text=text if level >= 0.14 and not uncertain else "",
        confidence=level,
        engine=engine,
        uncertain_number=uncertain,
    )


class LocalModels:
    def __init__(self, root):
        self.root = Path(root) / "models"
        self.piper = {}
        self.asr = None
        self.vosk = None

    def decode(self, samples, lang, hints):
        parts, _ = self.asr.transcribe(
            samples,
            task="transcribe",
            language=lang,
            condition_on_previous_text=False,
            temperature=0,
            beam_size=3,
            word_timestamps=True,
            hotwords=hints or None,
            max_new_tokens=128,
        )
        text = []
        words = []
        for part in parts:
            if (
                part.no_speech_prob >= 0.65
                or part.avg_logprob < -1.1
                or part.compression_ratio > 2.4
            ):
                return recognition(lang, "", [], ENGINE)
            text.append(part.text.strip())
            words.extend((w.word, w.probability) for w in part.words or [])
        return recognition(lang, " ".join(text), words, ENGINE)

    def transcribe(self, samples, lang, engine, hints):
        def vosk(code):
            from voice_vosk import Vosk

            if self.vosk is None:
                self.vosk = Vosk(self.root)
            text, words = self.vosk.decode(samples, code, engine == "vosk-large")
            return recognition(
                code, text, words, "vosk-large" if engine == "vosk-large" else "vosk"
            )

        if engine not in ("vosk", "vosk-large", ENGINE):
            raise ValueError("engine")
        if lang is None:
            # Both narrow commands and short names are recognized independently of the selection.
            return max(
                [vosk("kk"), vosk("ru")],
                key=lambda r: (
                    bool(switch(r["text"])),
                    normalized(r["text"]) in {"самғау", "самгау"},
                    r["confidence"],
                ),
            )
        if engine == ENGINE:
            if self.asr is None:
                from faster_whisper import WhisperModel

                self.asr = WhisperModel(
                    str(self.root / "asr"),
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                    cpu_threads=4,
                )
            result = self.decode(samples, lang, hints)
        else:
            result = vosk(lang)
        if len(samples) < 7 * SAMPLE_RATE and not switch(result["text"]):
            other = "ru" if lang == "kk" else "kk"
            alternative = vosk(other)
            if (
                switch(alternative["text"]) == other
                and alternative["confidence"] >= 0.38
            ):
                return alternative
        if engine == "vosk" and result["text"] and not switch(result["text"]):
            result["text"] = self.vosk.recover_legal_word(samples, result["text"], lang)
            if lang == "ru":
                result["text"] = self.vosk.recover_control(samples, result["text"])
        return result

    def synthesize(self, text, lang, rate, speaker):
        from piper_tts import PiperVoice, SynthesisConfig

        if lang not in self.piper:
            path = self.root / ("tts-" + lang) / (VOICES[lang] + ".onnx")
            self.piper[lang] = PiperVoice.load(str(path), use_cuda=False)
        voice = self.piper[lang]
        if speaker is None:
            speaker = 3 if lang == "kk" else 0
        if not 0 <= speaker < voice.config.num_speakers:
            raise ValueError("speaker")
        config = SynthesisConfig(
            speaker_id=speaker, length_scale=1.1 ** -max(-4, min(4, rate))
        )
        data = []
        sr = voice.config.sample_rate
        for frame in voice.synthesize(text, syn_config=config):
            if (
                frame.sample_rate != sr
                or frame.sample_width != 2
                or frame.sample_channels != 1
            ):
                raise ValueError("PCM")
            data.append(frame.audio_int16_bytes)
        if not data:
            raise ValueError("no speech")
        return {"sr": sr}, (b"\x00\x00" * int(sr * 0.16)).join(data)

    def handle(self, request, raw):
        import numpy as np

        op = request.pop("op")
        if op == "tts":
            return self.synthesize(**request)
        if op == "asr":
            return self.transcribe(np.frombuffer(raw, dtype="<f4"), **request), b""
        raise ValueError("operation")


def worker(root):
    os.environ.update(
        HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1"
    )
    import onnxruntime as ort

    ort.disable_telemetry_events()
    models = LocalModels(root)
    while True:
        try:
            request, raw = read_packet(sys.stdin.buffer)
        except EOFError:
            return
        try:
            metadata, data = models.handle(request, raw)
            send_packet(sys.stdout.buffer, metadata, data)
            del metadata, data
        except Exception as exc:
            # Do not return exception text: native errors can include the utterance.
            send_packet(sys.stdout.buffer, {"error": type(exc).__name__})
        finally:
            del request, raw
