"""Vosk public C API, with explicit local paths and no Python model downloader."""

import contextlib
import ctypes as c
import difflib
import json
import os

RU_CONTROLS = (
    "назови источник",
    "источник",
    "назовите источник",
    "полностью",
    "прочитай полностью",
    "полностью пожалуйста",
    "пауза",
    "повтори",
    "повторите",
    "ещё раз",
    "повтори ещё раз",
    "медленнее",
    "повтори медленнее",
    "быстрее",
    "помощь",
    "справка",
    "продолжи",
    "продолжите",
    "дальше",
    "до свидания",
    "заверши разговор",
    "заверши сеанс",
    "завершить разговор",
    "завершить сеанс",
    "остановись",
    "стоп",
    "следующий",
    "предыдущий",
)


class Vosk:
    def __init__(self, root):
        self.root = root
        self.models = {}
        runtime = root / "runner" / "vosk"
        if os.name == "nt":
            self.dll_dir = os.add_dll_directory(str(runtime))
        self.lib = c.CDLL(
            str(runtime / ("libvosk.dll" if os.name == "nt" else "libvosk.dyld"))
        )
        ptr = c.c_void_p
        for name, args, result in [
            ("set_log_level", [c.c_int], None),
            ("model_new", [c.c_char_p], ptr),
            ("recognizer_new", [ptr, c.c_float], ptr),
            ("recognizer_new_grm", [ptr, c.c_float, c.c_char_p], ptr),
            ("recognizer_set_words", [ptr, c.c_int], None),
            ("recognizer_accept_waveform", [ptr, c.c_char_p, c.c_int], c.c_int),
            ("recognizer_final_result", [ptr], c.c_char_p),
            ("recognizer_result", [ptr], c.c_char_p),
            ("recognizer_free", [ptr], None),
        ]:
            fn = getattr(self.lib, "vosk_" + name)
            fn.argtypes = args
            fn.restype = result
        self.lib.vosk_set_log_level(-1)

    def recover_control(self, samples, text):
        """Ask the Russian model a second time only about plausible short controls."""
        from voice_worker import numeric

        if (
            not text
            or text in RU_CONTROLS
            or len(samples) > 56000
            or numeric(text)
            or {"не", "нет", "никогда"}.intersection(text.split())
        ):
            return text
        heard = text.replace(" ", "")
        if len(heard) < 4:
            return text
        plausible = set()
        for phrase in RU_CONTROLS:
            target = phrase.replace(" ", "")
            if target[0] != heard[0] or len(target) < 4:
                continue
            if phrase.startswith(("заверш", "до свидания")) and heard[:5] != target[:5]:
                continue
            if difflib.SequenceMatcher(a=heard, b=target).ratio() >= 0.62:
                plausible.add(phrase)
        if plausible:
            candidate, words = self.decode(samples, "ru", grammar=RU_CONTROLS)
            if candidate in plausible and words and min(c for _, c in words) >= 0.90:
                return candidate
        return text

    def decode(self, samples, lang, large=False, grammar=None):
        import numpy as np

        key = ("large-" if large and lang == "kk" else "") + lang
        if key not in self.models:
            path = self.root / ("vosk-" + key)
            # Some Kaldi Windows routines still use narrow path APIs. Resolve only
            # ASCII asset names inside the single-purpose worker process.
            if os.name == "nt":
                with contextlib.chdir(self.root):
                    model = self.lib.vosk_model_new(path.name.encode("ascii"))
            else:
                model = self.lib.vosk_model_new(str(path).encode("utf8"))
            if not model:
                raise ValueError("Vosk " + key)
            self.models[key] = model
        if grammar:
            choices = json.dumps([*grammar, "[unk]"], ensure_ascii=False).encode("utf8")
            rec = self.lib.vosk_recognizer_new_grm(self.models[key], 16000, choices)
        else:
            rec = self.lib.vosk_recognizer_new(self.models[key], 16000)
        if not rec:
            raise RuntimeError("Vosk")
        words = []
        text = []

        def append(payload):
            result = json.loads(payload)
            words.extend((w["word"], w["conf"]) for w in result.get("result", []))
            text.append(result.get("text", ""))

        try:
            self.lib.vosk_recognizer_set_words(rec, 1)
            pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
            for start in range(0, len(pcm), 8000):
                chunk = pcm[start : start + 8000]
                code = self.lib.vosk_recognizer_accept_waveform(rec, chunk, len(chunk))
                if code < 0:
                    raise RuntimeError("Vosk PCM")
                if code:
                    append(self.lib.vosk_recognizer_result(rec))
            append(self.lib.vosk_recognizer_final_result(rec))
        finally:
            self.lib.vosk_recognizer_free(rec)
        return " ".join(text).strip(), words
