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


# Identical grammar for initial language choice, mid-turn control and both
# acoustic decoders. A language or place mentioned inside a question is inert.
_RU_TURN = (
    r"(?:(?:а|теперь|дальше|далее|пожалуйста|давайте|давай) ){0,3}"
    r"(?:(?:ответь(?:те)?|отвечай(?:те)?|говори(?:те)?|скажи(?:те)?|"
    r"продолжай(?:те)?|продолжи(?:те)?|перейди(?:те)?|переключи(?:сь|тесь)|"
    r"можно (?:перейти|продолжить|говорить)) (?:со мной )?)?"
    r"(?:(?:дальше|далее|пожалуйста) )?"
)
_KK_TURN = (
    r"(?:жауап (?:беріңіз|бер|берсеңіз)|сөйле(?:с)?(?:ңіз|іңіз)?|сөйле(?:сей|й)ік|айт(?:ыңыз)?|"
    r"жалғастыр(?:ыңыз)?)(?:шы|ші)?"
)


def switch(text):
    words = normalized(text).replace("ё", "е")
    for lang, ru_name, kk_name, target in (
        ("ru", r"по русски|порусски|на русском(?: языке)?|на русский(?: язык)?", r"орысша|орыс тілінде", "орыс"),
        ("kk", r"по казахски|на казахском(?: языке)?|на казахский(?: язык)?", r"қазақша|қазақ тілі(?:нде)?", "қазақ"),
    ):
        if re.fullmatch(
            rf"(?:(?:давайте|давай) )?(?:продолжим|продолжай(?:те)?|продолжи(?:те)?) "
            rf"(?:(?:этот|наш) )?(?:разговор|диалог|беседу) (?:{ru_name})(?: пожалуйста)?|"
            rf"{_RU_TURN}(?:{ru_name})(?: пожалуйста)?|"
            rf"(?:(?:енді|бұдан былай|әрі қарай|бұдан әрі|өтінемін) )?"
            rf"(?:(?:менімен |бізбен )?(?:{kk_name})(?: {_KK_TURN})?|"
            rf"{target} тіліне (?:ауыс|көш)(?:сақ бола ма|сек бола ма|айық|ейік|ыңыз|іңіз)?|"
            rf"{target}шаға (?:ауыс|көш)(?:ыңыз|іңіз)?)(?: өтінемін)?",
            words,
        ):
            return lang
    if words in ("русский", "русский язык"):
        return "ru"
    if words == "казакша":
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


def reference_path(text, lang):
    """Retain numeral order, hyphens and legal roles while ignoring inflection."""
    tokens = []
    for word in re.findall(r"\d+(?:-\d+)*|[^\W\d_]+", normalize(text, lang)):
        if word[0].isdigit():
            tokens.append(word)
        elif word.startswith(("подпункт", "тармақша")) or word in {"пп", "подп"}:
            tokens.append("subpoint")
        elif word.startswith(("пункт", "тармақ", "тармағ")):
            tokens.append("point")
        elif word.startswith(("стать", "бап", "баб")):
            tokens.append("article")
    return tuple(tokens)


def verify_references(result, samples, recognizer):
    """An unstable reference prompts a retry. An alternate can never replace it."""
    import numpy as np

    lang = result["lang"]
    path = reference_path(result["text"], lang)
    if sum(token[0].isdigit() for token in path) < 2 and "subpoint" not in path:
        return result
    # The same acoustic model can repeat a substitution with high confidence.
    # This is a sensitivity check only. It cannot establish independent evidence.
    # All three sequences of values must agree. At least two complete role
    # sequences are required. A missing noun in the remaining one is acceptable
    # only if every role it did hear appears in the original at the same offset.
    values = tuple(t for t in path if t[0].isdigit())
    complete = False
    decline = {**result, "text": "", "uncertain_number": True}
    if not values:
        return decline
    for rate in (0.90, 1.10):
        positions = np.arange(round(len(samples) / rate)) * rate
        pcm = np.interp(positions, np.arange(len(samples)), samples).astype("<f4")
        text, words = recognizer.decode(pcm, lang)
        alt = recognition(lang, text, words, "vosk")
        if not alt["text"] or alt["uncertain_number"]:
            return decline
        other = reference_path(alt["text"], lang)
        if tuple(t for t in other if t[0].isdigit()) != values:
            return decline
        remaining = iter(path)
        if any(item not in remaining for item in other):
            return decline
        complete |= other == path
    return result if complete else decline


HYBRID = "giga-vosk"


def _negated(text):
    return bool(re.search(
        r"\b(?:не|нет|нельзя|емес|жоқ|болмайды|керегі жоқ)\b|"
        r"(?:меңіз|маңыз|паңыз|пеңіз|баңыз|беңіз)(?:шы|ші)?\b|"
        r"\b(?:тоқта|ауыс|көш|жалғастыр|сөйле|қайтала|аяқта|оқы|бер|айт|ата|кідір|жап|үз)"
        r"(?:ма|ме|па|пе|ба|бе)(?:шы|ші|йық|йік|сын|сін)?\b",
        normalized(text),
    ))


def _values(path):
    return tuple(token for token in path if token[0].isdigit())


def _protected_disagreement(left, right, lang):
    """Compare unconstrained words, without a database or nearest-name lookup.

    Strip the closed vocabulary of a request, not arbitrary proper names.
    If a city, district, name or other restriction was lost, retry. Neither
    decoder may implicitly select the station or campaign in that case.
    """
    from engine import _ADDRESS_TERMS, _LEXICON

    a, b = normalize(left, lang), normalize(right, lang)
    if a == b:
        return False
    pair = (a, b)
    place = r"\b(?:участок|участк\w*|учаске\w*|адрес\w*|мекен-?жай\w*|город(?:а|е)?|қала(?:сы\w*|да|ның))\b"
    people = r"\b(?:кандидат\w*|үміткер\w*|округ\w*|выдвину\w*|тіркел\w*|ұсыныл\w*)\b"
    if any(re.search(place, x) for x in pair):
        def remainder(value):
            return tuple(w for w in value.split()
                         if not _ADDRESS_TERMS.fullmatch(w)
                         and not re.fullmatch(r"город(?:а|е)?|қала(?:сы\w*|да|ның)|а|ал|ше", w))
        if remainder(a) != remainder(b):
            return True
        # Retain the distinction between an article, a position, an
        # address and a numbered directory or electoral district.
        if _values(reference_path(a, lang)) and bool(re.search(place, a)) != bool(re.search(place, b)):
            return True
    if any(re.search(people, x) for x in pair):
        if _LEXICON.sub("", a).split() != _LEXICON.sub("", b).split():
            return True
        for status in (r"выдвину|ұсыныл|ұсынды", r"зарегистрир|тіркел"):
            if bool(re.search(status, a)) != bool(re.search(status, b)):
                return True
    return False


def _control(text, lang):
    from session import COMMANDS

    cmd = normalize(text, lang)
    return next((key for key, pattern in COMMANDS.items() if re.fullmatch(pattern, cmd)), None)


def _split_compound(dictionary, ctc):
    """One dictionary compound split by CTC with a single consonant error.

    Only common nouns are eligible. All words outside that boundary must
    be identical. Exclude proper names, places, numbers and other modifiers.
    """
    tokens = dictionary.split()
    parts = ctc.split()
    if len(parts) != len(tokens) + 1:
        return False
    for i, token in enumerate(tokens):
        if not token.startswith(("құлаққап", "дереккөз", "мекенжай", "қолжетім", "бағдарлам")):
            continue
        if tokens[:i] != parts[:i] or tokens[i + 1:] != parts[i + 2:]:
            continue
        prefix, ending = parts[i:i + 2]
        if len(prefix) < 3 or len(ending) < 3 or not token.startswith(prefix):
            continue
        rest = token[len(prefix):]
        if len(rest) == len(ending):
            return sum(a != b for a, b in zip(rest, ending)) <= 1
        # A repeated consonant at a morpheme boundary can collapse in CTC.
        return prefix[-1] + ending == rest
    return False


def _same_declined_scope(left, right, lang):
    """Only inflections within a non-disclosing request can differ here.

    Never drop a token, name, clause, status or number. A question about a
    person's own registration without an ID, or a request to recommend a
    person, must still pass through the ordinary dialogue refusal.
    """
    from engine import _ADDRESS_TERMS, requests_endorsement

    a, b = (normalize(s, lang).split() for s in (left, right))
    if not 2 <= len(a) == len(b) <= 7 or re.search(r"[.,;!?]", left + right):
        return False
    mismatch = [(x, y) for x, y in zip(a, b) if x != y]
    if len(mismatch) != 1:
        return False
    x, y = mismatch[0]
    for words in (a, b):
        q = " ".join(words)
        if (reference_path(q, lang) or _negated(q) or switch(q) or _control(q, lang)
                or re.search(r"\b(?:и|но|или|затем|либо|а|және|ал|немесе|мен|кейін)\b", q)):
            return False
    if all(requests_endorsement(" ".join(t)) for t in (a, b)):
        # A plural and a singular request are not equivalent. Restrict
        # spelling differences to singular possessive/accusative forms.
        role = re.compile(r"(кандидат|депутат|үміткер)(?:ы|і|ты|ті|ды|ді|ны|ні)")
        first, second = role.fullmatch(x), role.fullmatch(y)
        return bool(lang == "kk" and first and second and first[1] == second[1]
                    and all(w == x or re.fullmatch(
                        r"кім|қай|қандай|сіз|маған|ұсын(?:ар|асыз)\w*|қолдай\w*|едіңіз\w*",
                        w,
                    ) for w in a))
    # Personal assignment is not in the precinct directory. Require the
    # same first-person marker used by the directory veto, with only a
    # common administrative noun inflected. Exclude open-class qualifiers.
    if lang == "ru":
        registration = re.compile(r"(прописк|регистраци|приписк|прикреплени)(?:е|и|ю|а|у|я)")
        first, second = registration.fullmatch(x), registration.fullmatch(y)
        return bool(first and second and first[1] == second[1]
                    and re.search(r"\b(?:мой участ|моего участ)", " ".join(a))
                    and all(w == x or _ADDRESS_TERMS.fullmatch(w) for w in a))
    return False


def _fused_equipment(first, second):
    """Vosk kept a common noun. CTC attached a receipt verb to that noun.

    A full, closed equipment name is required. Compare a long consonant
    stem with at most one dropped internal consonant. Neither competing
    names, return instructions, qualifications nor open phrases qualify.
    """
    from engine import GROUPS

    a, b = first.split(), second.split()
    if not 2 <= len(a) == len(b) <= 4 or a[:-1] != b[:-1]:
        return False
    if not re.fullmatch(
        r"(?:кто|кому|где|откуда|как)(?: (?:может|могут|можно|могу|нам|мне)){0,2}",
        " ".join(a[:-1]),
    ):
        return False
    obj = re.fullmatch(
        r"(гарнитур)[ауые]|(наушник|приемник|микрофон|переходник)(?:и|а|у|ы)?", a[-1]
    )
    if not obj:
        return False
    stem = obj[1] or obj[2]
    verbs = next(group.split() for group in GROUPS if group.startswith("взять "))
    for verb in verbs:
        if len(verb) < 3 or not b[-1].startswith(verb):
            continue
        tail = b[-1][len(verb):]
        if len(tail) < 7 or (obj[1] and tail[-1] not in "ауые"):
            continue
        heard = tail[:-1] if tail[-1] in "ауыеи" else tail
        if len(heard) < 7:
            continue
        if heard == stem or any(
            stem[i] not in "аеёиоуыэюяьъ" and stem[:i] + stem[i+1:] == heard
            for i in range(1, len(stem)-1)
        ):
            return True
    return False


def _short_domain_phrase(old, new, lang):
    """A complete control or an attested domain word in a short question.

    Never search for a command as a substring in a longer utterance, and
    never prefer a shorter hypothesis that might have lost a qualification.
    """
    from engine import GROUPS, requests_endorsement, terms

    first, second = normalize(old, lang), normalize(new, lang)
    if len(first.split()) > 6 or len(second.split()) > 6:
        return False
    if requests_endorsement(second) or switch(second):
        return False
    # A lost word boundary in CTC should not turn an otherwise intact
    # source control into a question about a different topic.
    if _control(old, lang) and len(first.split()) >= len(second.split()) and not _control(new, lang):
        return True
    if len(first.split()) != len(second.split()):
        return False
    vocabulary = {group.split()[0] for group in GROUPS}
    seen, proposed = terms(first) & vocabulary, terms(second) & vocabulary
    return bool(seen - proposed and not proposed - seen)


def _corroborate_missing(samples, model, legacy, text):
    """A second CTC reading can confirm, but never supply, a Vosk value.

    If CTC heard a different number, stop. If it heard none at all and
    Vosk was already confident, try two bounded playback speeds. Require
    agreement in both value and role and reject any competing value.
    """
    import numpy as np

    lang = legacy["lang"]
    expected = reference_path(legacy["text"], lang)
    if (legacy["uncertain_number"] or not _values(expected) or
            _values(reference_path(text, lang)) or len(samples) > SAMPLE_RATE * 6):
        return False
    match = False
    for rate in (0.85, 1.15):
        positions = np.arange(round(len(samples) / rate)) * rate
        alt, words = model.decode(np.interp(positions, np.arange(len(samples)), samples).astype("<f4"))
        path = reference_path(alt, lang)
        if _values(path):
            if path != expected or _negated(alt) != _negated(legacy["text"]):
                return False
            if min((p for _, p in words), default=0) >= 0.38:
                match = True
    return match


def combine(lang, legacy, original, text, words):
    """Select one intact hypothesis. Never synthesize a number or a new phrase.

    Original is the unfiltered Vosk transcript. The filtered result can be
    empty because the independent reference or confidence check failed.
    A CTC letter posterior and a Vosk word confidence are not comparable.
    """
    def picked(row, mode):
        return dict(row, engine=HYBRID + "/" + mode)

    def retry(number=False):
        return dict(text="", lang=lang, engine=HYBRID + "/conflict",
                    confidence=0.0, uncertain_number=number)

    old = legacy["text"]
    if lang == "kk":
        # Orthographic word boundaries only. No fuzzy matching of names.
        text = re.sub(r"\b(мекен) (жай|жайы|жайын|жайдың|жайда|жайға)\b", r"\1\2", text)
        text = re.sub(r"\b(құлақ) (қап(?:ты|тың|тан|та|қа|пен)?)\b", r"\1\2", text)
        text = re.sub(r"\b(дерек) (көз(?:і|ді|ін|дің|дері)?)\b", r"\1\2", text)
    vpath = reference_path(original, lang)
    path = reference_path(text, lang)
    # CTC can misspell the spoken separator in a compound legal reference.
    # Only check the separator between two identically recognized values.
    # The delivered path, including the hyphen, must already be present in
    # the language-specific recognizer. Never add a digit or infer a role.
    if old and "article" in vpath and any("-" in token for token in _values(vpath)):
        checked = re.sub(r"\bд[еи][фх][ие][сз]\b", "дефис", text)
        if reference_path(checked, lang) == vpath and checked != text:
            path = vpath
            text = checked
    numbers = _values(path)
    if legacy["uncertain_number"] or numbers != _values(vpath):
        return retry(True)
    if numbers:
        # This preserves Vosk's confidence and tempo checks even when the
        # multilingual decoder has a very confident alternative.
        if not old or _values(reference_path(old, lang)) != numbers:
            return retry(True)
        if path != reference_path(old, lang):
            return retry(True)
    if _negated(text) != _negated(original):
        return retry(bool(numbers))
    if text and original and _protected_disagreement(original, text, lang):
        if (not vpath and not path and legacy["lang"] == lang and old == original
                and legacy["confidence"] >= 0.85
                and min((p for _, p in words), default=0) >= 0.38
                and _same_declined_scope(old, text, lang)):
            return picked(legacy, "vosk")
        return retry(bool(numbers))
    target = switch(old)
    new_target = switch(text)
    level = min((score for _, score in words), default=0.0)
    if text and old and not numbers:
        first = target or _control(old, lang)
        second = new_target or _control(text, lang)
        if first and second and first != second:
            return retry()
        if (first and not second and len(text.split()) > len(old.split()) + 1 or
                second and not first and len(old.split()) > len(text.split()) + 1):
            return retry()
    if target and new_target and target != new_target:
        return retry()
    if target and not numbers:
        return picked(legacy, "vosk")
    if not text or level < 0.14:
        return picked(legacy, "vosk")
    # Keep the spelling of compound words from the language-specific
    # dictionary when CTC produces exactly the same letters in separate words.
    squash = lambda s: normalized(s).replace(" ", "")
    if old and (squash(old) == squash(text) or numbers and path != vpath):
        return picked(legacy, "agreement")
    if old and lang == "kk" and not numbers and _split_compound(old, text):
        return picked(legacy, "vosk")
    if (lang == legacy["lang"] == "ru" and not vpath and not path and old == original
            and legacy["confidence"] >= 0.90 and not _negated(old)
            and not re.search(r"[.,;!?]", old + text)
            and _fused_equipment(normalize(old, lang), normalize(text, lang))):
        return picked(legacy, "vosk")
    if old and not numbers and legacy["confidence"] >= 0.55 and _short_domain_phrase(old, text, lang):
        return picked(legacy, "vosk")
    if new_target and level < 0.38:
        return retry()
    if numbers and (len(numbers) > 1 or "subpoint" in vpath or any("-" in n for n in numbers)):
        return picked(legacy, "agreement")
    return dict(text=text, lang=new_target or lang, confidence=level,
                uncertain_number=False, engine=HYBRID + "/ctc")


class LocalModels:
    def __init__(self, root):
        self.root = Path(root) / "models"
        self.piper = {}
        self.asr = None
        self.vosk = None
        self.giga = None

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
        raw = {}

        def vosk(code):
            from voice_vosk import Vosk

            if self.vosk is None:
                self.vosk = Vosk(self.root)
            text, words = self.vosk.decode(samples, code, engine == "vosk-large")
            raw[code] = text
            return recognition(
                code, text, words, "vosk-large" if engine == "vosk-large" else "vosk"
            )

        if engine not in ("vosk", "vosk-large", ENGINE, HYBRID):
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
                if engine != HYBRID:
                    return alternative
                if _negated(raw[lang]):
                    return dict(result, text="", engine=HYBRID + "/conflict")
                if not result["uncertain_number"] and not _values(reference_path(raw[lang], lang)):
                    result = alternative
        if engine in ("vosk", HYBRID) and result["text"] and not switch(result["text"]):
            result["text"] = self.vosk.recover_legal_word(samples, result["text"], lang)
            if lang == "ru":
                result["text"] = self.vosk.recover_control(samples, result["text"])
            result = verify_references(result, samples, self.vosk)
        if engine == HYBRID:
            from giga import Giga

            if self.giga is None:
                self.giga = Giga(self.root / "giga")
            text, words = self.giga.decode(samples)
            if (_negated(text) == _negated(result["text"]) and
                    not _protected_disagreement(raw[lang], text, lang) and
                    _corroborate_missing(samples, self.giga, result, text)):
                return dict(result, engine=HYBRID + "/agreement")
            return combine(lang, result, raw[result["lang"]], text, words)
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
