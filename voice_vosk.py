"""Vosk public C API, with explicit local paths and no Python model downloader."""

import contextlib
import ctypes as c
import difflib
import json
import os
import re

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

    def _confirm_article(self, samples, lang, words, slot, replacement, vocabulary):
        """Corroborate one uncertain non-numeric token, never supply a missing word."""
        import numpy as np

        original = " ".join(words)
        if not 0 < len(samples) <= 80000:
            return original
        # This function receives text after the ordinary uncertainty gate. A
        # fresh unrestricted pass must agree, including tense and negation.
        raw, evidence = self.decode(samples, lang)
        if raw != original or [w for w, _ in evidence] != words:
            return original
        if not 0.35 <= evidence[slot][1] < 0.85 or any(
            not score >= 0.90 for i, (_, score) in enumerate(evidence) if i != slot
        ):
            return original
        wanted = words.copy()
        wanted[slot] = replacement
        # Include the original acoustic competitor, never a forced choice.
        grammar = list(dict.fromkeys(vocabulary + words + [replacement]))
        for scale in ((1.0, 0.97) if lang == "ru" else (1.08, 1.10)):
            pcm = samples
            if scale != 1.0:
                positions = np.arange(round(len(samples) / scale)) * scale
                pcm = np.interp(positions, np.arange(len(samples)), samples).astype("<f4")
            text, proof = self.decode(pcm, lang, grammar=grammar)
            if (
                text.split() != wanted
                or [w for w, _ in proof] != wanted
                or any(not score >= 0.95 for _, score in proof)
            ):
                return original
        return " ".join(wanted)

    def recover_legal_word(self, samples, text, lang):
        """Confirm one legal noun or reading verb, keeping every number word."""
        from voice_text import UNITS, TEENS, TENS, HUNDREDS
        from engine import normalize

        if not text or len(samples) > 112000:
            return text
        words = text.split()
        verb = False
        if lang == "kk":
            if not re.search(r"\b(?:оқ\w+|айтыл\w+|жазыл\w+|көрсетіл\w+)\b", text):
                return text
            nouns = "бап бапты бапта баптың баптан бапқа".split()
            vocabulary = (
                "бірінші екінші үшінші төртінші бесінші алтыншы жетінші сегізінші тоғызыншы оныншы "
                "жүз мың тармағы тармақ тармағын тармақша тармақшасын толық оқыңыз оқып беріңіз "
                "мәтін не айтылған не жазылған көрсетілген жоқ емес оқымаңыз сызықша"
            )
            candidates = [
                i
                for i, w in enumerate(words)
                if i
                and w not in nouns
                and w.startswith("ба")
                and len(w) >= 4
                and words[i - 1].endswith(("інші", "ыншы", "нші", "ншы"))
                and any(difflib.SequenceMatcher(a=w, b=n).ratio() >= 0.8 for n in nouns)
            ]
            if len(candidates) != 1:
                return text
            i = candidates[0]
        elif lang == "ru":
            if not re.search(r"\b(?:проч\w+|читай\w*|озвуч\w*)\b", text):
                return text
            nouns = "статья статью статье статьи".split()
            verb = bool(
                re.fullmatch(r"прочитал(?:и|а)?", words[0])
                and re.fullmatch(
                    r"\w+ (?:статью \d+|\d+ статью) (?:полностью|целиком)",
                    normalize(text, lang),
                )
            )
            candidates = [
                i
                for i, w in enumerate(words)
                if w in nouns and words[i + 1 : i + 2] == ["в"]
            ]
            if not verb and len(candidates) != 1:
                return text
            i = 0 if verb else candidates[0]
            vocabulary = (
                "прочти прочтите прочитай прочитать читай озвучь озвучьте целиком полностью "
                "подпункт пункт пункта назовите первую вторую третью дефис не нет пожалуйста "
                "прошу содержание в тысяча тысяч " + " ".join(TEENS + HUNDREDS)
            )
        else:
            return text
        grammar = [
            w
            for w in dict.fromkeys(
                vocabulary.split() + nouns + UNITS[lang] + TENS[lang]
            )
            if w != "_"
        ]
        if verb:
            forms = [
                stem + ending
                for stem in ("чита", "прочита")
                for ending in ("л", "ли", "ла", "йте", "ют", "ет")
            ]
            return self._confirm_article(
                samples, lang, words, i, "прочитай",
                grammar + forms + "посчитали надо когда зачем менять никогда".split(),
            )
        if (
            lang == "kk"
            and len(words) == i + 3
            and words[i + 1] == "не"
            and words[i + 2] in ("айтылған", "көрсетілген", "жазылған")
            and re.fullmatch(r"\d+", normalize(" ".join(words[:i]), lang))
        ):
            # A negative result here must not fall back to the noun-only
            # grammar, which excludes the original competing word.
            return self._confirm_article(
                samples, lang, words, i, "бапта",
                grammar + "айтылмаған жазылмаған көрсетілмеген оқымай".split(),
            )
        alt, confidence = self.decode(samples, lang, grammar=grammar)
        # Require every number, command and inserted Kazakh noun to have a
        # strong second decoding. Russian case inflection keeps the original lemma.
        if not confidence or any(
            c < 0.90 for w, c in confidence if lang != "ru" or w not in nouns
        ):
            return text
        tokens = alt.split()
        # Compare all tokens outside the single noun, including the original
        # ordinal, hyphens and negation. Never accept a new or truncated number.
        if (
            len(tokens) > i
            and tokens[i] in nouns
            and tokens[:i] == words[:i]
            and tokens[i + 1 :] == words[i + (2 if lang == "ru" else 1) :]
        ):
            return alt
        return text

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
