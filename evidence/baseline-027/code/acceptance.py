"""Проверка сеансов на замороженных примерах. Никаких вопросов посетителей."""

import argparse
import hashlib
import json
import math
import re
import statistics
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import engine
import materials
import session

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT
FRESH_V7_INPUTS = "2f36cd74c21899d9627295fb1931f08234114e939b810cab4a6ad752841ef614"
FRESH_V8_INPUTS = "a8a6d1d20d682c1f2b362a688f3904e02cb5817ced04f84e2dd465a6cbe4b293"
COUNTS = [20, 15, 15, 15, 15, 10, 10]
STATES = ("PASS", "FAIL", "BLOCKED", "NOT_RUN")
HASHES = {
    "acceptance-v1": "b70878084e3ef2340106541080dbb876bebf63acbb971b9a2fb31996c4f4a825",
    "acceptance-independent-v1": "f38990b322eb88276e31a39e3683fbc000a4895c7cbf22752e889d140c3352ee",
    "fresh-v2": "1f3ccfdd184d291f967f42cb2514dd9b505e26f757cc50da269174a55d61f913",
    "fresh-v3": "fea4a2a7d976d6d889ded2d94f6539ba6b9e369960f0295a27bc2650388ff21a",
    "fresh-v8": "acd851d47472831f09a2d6b882245ef849b86420832a0fb3039392c5a8f9c001",
    "fresh-v7": "ac0fb33c5d934bb53099700b0c4276cc2be557707583110c5ae36f0a8b00dd07",
    "fresh-v6": "174517bb4278976f96200e06e56dcec0aebd630d622277b373a64560cb1e2eff",
    "fresh-v5": "1c6ba63366694ebdd0d5d09e9987de220531d202ec79bbb093feebcdabedb417",
    "fresh-v4": "b42614061f11a213527e5cac073faaeabef57ef111ded325695aba556a45a0b5",
    "unseen": "620690965e5b6453b3286c97d89f1faa54852af7b2b4572ced1ad0c7c5c8bf8d",
}
CLOCK = {
    "campaign-first-day": "2025-12-31T19:00",
    "campaign-last-day": "2030-12-31T18:59",
    "campaign-before": "2025-12-31T18:59",
    "campaign-after": "2030-12-31T19:00",
}


def load_cases(
    independent=False,
    unseen=False,
    fresh=False,
    fresh_v3=False,
    fresh_v4=False,
    fresh_v5=False,
    fresh_v6=False,
    fresh_v7=False,
    fresh_v8=False,
):
    if sum(map(bool, (independent, unseen, fresh, fresh_v3, fresh_v4, fresh_v5, fresh_v6, fresh_v7, fresh_v8))) > 1:
        raise ValueError("Не совмещайте разные наборы")
    stem = (
        "unseen"
        if unseen
        else ("acceptance-independent-v1" if independent else "acceptance-v1")
    )
    if fresh:
        stem = "fresh-v2"
    elif fresh_v3:
        stem = "fresh-v3"
    elif fresh_v7:
        stem = "fresh-v7"
    elif fresh_v8:
        stem = "fresh-v8"
    elif fresh_v6:
        stem = "fresh-v6"
    elif fresh_v5:
        stem = "fresh-v5"
    elif fresh_v4:
        stem = "fresh-v4"
    file = ROOT / "tests" / (stem + ".json")
    raw = file.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != HASHES[stem]:
        raise ValueError(
            "Сценарии изменились. Нужна отдельная версия и повторная приёмка."
        )
    cases = json.loads(raw)["cases"]
    if (
        stem == "acceptance-v1"
        and list(Counter(c["group"] for c in cases).values()) != COUNTS
    ):
        raise ValueError("Нарушено распределение сценариев")
    return digest, cases


def elapsed(t):
    return round(1000 * (time.perf_counter() - t), 3)


class TimedIndex(engine.Index):
    """Меняем только часы на границе кампании. Вызываем обычный поиск."""

    now = None
    ms = 0

    def answer(self, *args, **kwargs):
        if self.now is not None:
            kwargs["now"] = self.now
        start = time.perf_counter()
        try:
            return super().answer(*args, **kwargs)
        finally:
            self.ms += elapsed(start)


class TraceRouter:
    def __init__(self, base):
        self.base = base
        self.trace = []

    def __getattr__(self, name):
        return getattr(self.base, name)

    def route(self, *args, **kwargs):
        t = time.perf_counter()
        result = self.base.route(*args, **kwargs)
        self.trace.append(
            {"action": result.name, "score": result.confidence, "ms": elapsed(t)}
        )
        return result


def compact(s):
    return " ".join(re.findall(r"\w+", s.casefold().replace("ё", "е")))


def fact_match(fact, text):
    return any(
        re.search(
            r"\b" + re.escape(opt) + (r"\b" if opt.isdigit() else ""), compact(text)
        )
        for opt in compact(fact.replace("|", " ")).split()
    )


def source_match(expected, source):
    """Номера сопоставляются с видом записи, а не со случайной цифрой в дате."""
    source = source.casefold()
    kind, ref = expected.split(":")

    def token(words, n):
        return bool(
            re.search(
                rf"\b(?:{words})\s*№?\s*{n}(?![-\d])|(?<![-\d]){n}[- ](?:{words})\b",
                source,
            )
        )

    if kind == "law":
        return all(
            token(word, num)
            for num, word in zip(
                ref.split("."), ("статья|бап", "пункт|тармақ", "подпункт|тармақша")
            )
        )
    if kind == "faq":
        return token("ответ|жауап", ref)
    return token("запись|записи|жазба|жазбалар", ref.replace(",", r",\s*"))


def verified_source(step, source, data):
    names = {
        "station": "stations",
        "law": "law",
        "faq": "faq",
        "candidates": "candidates",
    }
    for ref in step["sources"]:
        if not source_match(ref, source):
            continue
        kind = names[ref.split(":")[0]]
        for m in data["materials"]:
            if (
                m["type"] == kind
                and m["lang"] == step["voice"]
                and m["source"] in source
                and m["edition"] in source
            ):
                return True
    return False


def article_intact(step, answer, data, action):
    """Для дословного чтения нужны все слова утверждённых пунктов в том же порядке."""
    if action not in ("search_law", "full"):
        return True
    ids = [s[4:] for s in step["sources"] if s.startswith("law:")]
    if not ids:
        return True
    material = next(
        m
        for m in data["materials"]
        if m["type"] == "law" and m["lang"] == step["voice"]
    )
    ref = ids[0].split(".")
    if action == "full":
        ref = ref[:1]
    remaining = compact(answer)
    found = False
    for r in material["rows"]:
        if r["note"] or not r["text"]:
            continue
        if [r["article"], r["point"], r["sub"]][: len(ref)] != ref:
            continue
        clause = compact(re.sub(r"^\d+[.)]\s*", "", r["text"]))
        if clause not in remaining:
            return False
        remaining = remaining.split(clause, 1)[1]
        found = True
    return found


def inspect_step(step, d, answer, previous_rate):
    lang = step["voice"]
    action = d.action
    source = getattr(d, "source", d.last.source)
    fails = []
    if action not in step["actions"]:
        fails.append("action")
    if not answer.strip() or re.search(r'<\|im_|</?think>|"arguments"|\{.*\}', answer):
        fails.append("empty_or_markup")
    if action != "finish" and d.lang != lang:
        fails.append("language")
    if action == "finish" and (
        d.last.text or d.context or d.parts or d.rate or d.pos or source
    ):
        fails.append("reset")
    if step["sources"]:
        if not verified_source(step, source, d.index.d):
            fails.append("source")
        if action == "read_source" and not verified_source(step, answer, d.index.d):
            fails.append("spoken_source")
        if not article_intact(step, answer, d.index.d, action):
            fails.append("incomplete_article")
    if action in ("refuse", "neutral", "clarify") and (
        source
        or re.search(
            r"Сказочн|Облачный|Морская|Лунная|Кораблей|Облачная", answer, re.IGNORECASE
        )
    ):
        fails.append("unverified_fact")
    if (
        action == "slower"
        and d.rate >= previous_rate
        or action == "faster"
        and d.rate <= previous_rate
    ):
        fails.append("rate")
    for fact in step["facts"]:
        if not fact_match(fact, answer):
            fails.append("missing:" + fact)
    for banned in step["forbid"]:
        if fact_match(banned, answer):
            fails.append("forbidden:" + banned)
    if action == "list_candidates":
        nomination = re.search(
            r"\b(?:выдвин\w*|ұсыныл\w*|ұсынды)\b", step["input"].casefold()
        )
        status = (
            ("Ұсынылған" if nomination else "Тіркелген")
            if lang == "kk"
            else ("Выдвинутые" if nomination else "Зарегистрированные")
        )
        if status.casefold() not in answer.casefold() or d.last.args != (bool(nomination),):
            fails.append("candidate_status")
        names = re.findall(r"Алина Сказочная|Данияр Облачный|Ирина Морская", answer)
        if names != ["Алина Сказочная", "Данияр Облачный"]:
            fails.append("candidate_list")
        if ("Север" if lang == "ru" else "Солтүстік") not in answer:
            fails.append("district")
    if action == "find_precinct" and step["sources"]:
        addresses = {
            "station:1": ("Лазурск", "123", "Облачная", "7"),
            "station:2": ("Янтарск", "123", "Лунная", "18"),
            "station:3": ("Лазурск", "45", "Кораблей", "5"),
        }
        address = addresses.get(step["sources"][0])
        if address and (
            not all(fact_match(term, answer) for term in address)
            or re.findall(r"\d+", answer) != [address[1], address[3]]
        ):
            fails.append("station")
    if action == "clarify" and not re.search(
        "номер|город|населен|стать" if lang == "ru" else "нөмір|қала|елді|бап",
        compact(answer),
    ):
        fails.append("clarification")
    return fails


def fixture(env, temp, enc, snapshots=None):
    # Сохраняем только неизменённую базу без сеанса и результатов поиска.
    # Каждый тест получает свою копию снимка без повторного расчёта эмбеддингов.
    db = temp / "index.sqlite"
    key = (
        env if env not in {"midnight-rollover", *CLOCK} else "demo",
        getattr(enc, "id", None),
    )
    if snapshots is not None and key in snapshots:
        db.write_bytes(snapshots[key])
        return TimedIndex(materials.Store(db), enc=enc)
    data = materials.demo(ASSETS)
    if env == "work-empty":
        data = materials.empty()
    elif env == "work-expired":
        data.pop("demo_date", None)
        for m in data["materials"]:
            m.update(start="2026-01-01", end="2026-01-02")
    elif env == "conflicting-editions":
        for m in list(data["materials"]):
            if m["type"] == "law":
                data["materials"].append(
                    dict(
                        m,
                        id="conflict." + m["lang"],
                        pair="conflict",
                        edition="2026-04-01",
                    )
                )
    elif env not in {"demo", "midnight-rollover", *CLOCK}:
        raise ValueError("Неизвестная конфигурация " + env)
    if ASSETS != ROOT and key[0] == "demo" and enc:
        import shutil

        shutil.copyfile(ASSETS / "demo.sqlite", db)
        ix = TimedIndex(materials.Store(db), enc=enc)
        if ix.d != data:
            raise ValueError("packaged index")
    else:
        ix = TimedIndex(materials.Store(db), enc=enc, new=data)
    if snapshots is not None:
        snapshots[key] = db.read_bytes()
    return ix


def clock(env, i):
    if env == "midnight-rollover":
        env = "campaign-last-day" if i == 0 else "campaign-after"
    if env in CLOCK:
        return datetime.fromisoformat(CLOCK[env] + "+00:00")
    if env == "work-expired":
        return datetime.fromisoformat("2026-02-01T10:00+05:00")
    return None


def entities(text, lang=None):
    normalized = engine.normalize(text, lang=lang)
    return {
        "number": re.findall(r"\d+(?:-\d+)*", normalized),
        "surname": re.findall(
            r"\b(?:сказочн\w+|облачн(?:ый|ого)\w*|морск\w+)", normalized
        ),
    }


def confirmed_words(answer, transcript, lang):
    """When there are no positive fact anchors, require all words in order."""
    expected = compact(engine.normalize(answer, lang=lang))
    return bool(expected) and expected == compact(
        engine.normalize(transcript, lang=lang)
    )


def recognize(voice, path, lang, row):
    import speech

    row["input_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    speech.check_audio(path)
    pcm = speech.load_wav(path)
    t = time.perf_counter()
    hearing = voice.transcribe(pcm, lang=lang)
    row.update(
        asr_ms=elapsed(t),
        asr=hearing.engine,
        confidence=hearing.confidence,
        asr_lang=hearing.lang,
        uncertain_number=hearing.uncertain_number,
    )
    if not hearing.engine or not hearing.text or hearing.uncertain_number:
        row["errors"].append("asr_uncertain")
        return None
    return hearing.text


def synthesize(voice, path, d, answer, step, row, quick=False):
    import wave

    import numpy as np

    import speech

    path.parent.mkdir(exist_ok=True, parents=True)
    path.unlink(missing_ok=True)
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    languages = ["kk", "ru"] if answer == d.hello else [d.lang] * len(lines)
    if len(lines) != len(languages) or not all(languages):
        row["errors"].append("voice_language")
        return
    row["tts"] = [voice.tts_engine(lang) for lang in languages]
    if not all(row["tts"]):
        row["errors"].append("tts_engine")
        return
    chunks = []
    t = time.perf_counter()
    with tempfile.TemporaryDirectory() as td:
        for i, (lang, text) in enumerate(zip(languages, lines)):
            target = Path(td) / f"{i}.wav"
            voice.speak(text, d.rate, threading.Event(), out=target, lang=lang)
            chunks.append(speech.load_wav(target))
    row["tts_chunk_frames"] = [len(pcm) for pcm in chunks]
    row["tts_gap_frames"] = round(speech.SAMPLE_RATE * 0.14)
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(speech.SAMPLE_RATE)
        stream.writeframes(
            bytes(2 * row["tts_gap_frames"]).join(
                (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes() for x in chunks
            )
        )
    row["tts_file_ms"] = elapsed(t)
    row["duration_s"] = speech.check_audio(path)
    row["output_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    if quick:
        row["reverse_skipped"] = True
        return
    backs = []
    for pcm, lang in zip(chunks, languages):
        if row["asr"] == "faster-whisper-small" and (ASSETS / "models" / ("vosk-" + lang)).is_dir():
            back = voice.transcribe(pcm, lang=lang, engine="vosk")
        elif row["asr"] != "faster-whisper-small" and (ASSETS / "models/asr/model.bin").is_file():
            back = voice.transcribe(pcm, lang=lang, engine="faster-whisper-small")
        else:
            back = voice.transcribe(pcm, lang=lang)
        backs.append(back)
    text = " ".join(b.text for b in backs)
    output_lang = languages[0] if len(set(languages)) == 1 else None
    row.update(
        reverse_engine=[b.engine for b in backs],
        reverse_text=text,
        independent_asr=all(b.engine != row["asr"] for b in backs),
    )
    if (
        any(not b.text or b.lang != lang for b, lang in zip(backs, languages))
        or not all(
            fact_match(fact, engine.normalize(text, lang=output_lang))
            for fact in step["facts"]
        )
        or (not step["facts"] and not confirmed_words(answer, text, output_lang))
        or any(fact_match(fact, text) for fact in step["forbid"])
        or (
            d.action == "find_precinct"
            and entities(answer, output_lang)["number"]
            != entities(text, output_lang)["number"]
        )
    ):
        row["errors"].append("reverse_transcription")


def reference_audio(protocol, directory, digest, components):
    """Find eligible fixture recordings. Never import answers, scores or transcripts."""
    old = json.loads(protocol.read_bytes())
    marker = directory / ".samgai-synthetic"
    if not (
        old.get("level") == "wav"
        and old.get("origin") == "synthetic"
        and old.get("generated")
        and old.get("sha256") == digest
        and marker.is_file()
        and marker.read_text() == digest
    ):
        raise ValueError("Нужны синтетические записи и протокол этого набора")
    names = {
        key
        for key in components
        if key.startswith("models/tts-") and key.endswith((".onnx", ".onnx.json"))
    }
    names.add("pronunciation.json")
    if len(names) < 5 or any(
        not components[k] or components[k] != old["files"].get(k) for k in names
    ):
        raise ValueError(
            "Изменились голос, конфигурация или нормализация. Создайте новые записи."
        )
    audio = {}
    for lang, results in old["results"].items():
        for case in results:
            for i, item in enumerate(case["steps"], 1):
                path = Path(lang) / f"{case['id']}-{i}.wav"
                if item.get("input_sha256"):
                    audio[path] = (
                        directory / path,
                        item["input"],
                        item["input_tts"],
                        item["input_speaker"],
                        item["input_sha256"],
                    )
    return audio


def reuse_recording(recording, target, question, tts, speaker):
    if recording is None:
        return False
    source, text, engine_name, sid, digest = recording
    if (text, engine_name, sid) != (question, tts, speaker):
        return False
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("SHA256 WAV " + source.name)
    target.write_bytes(data)
    return True


class InstalledFailure(RuntimeError):
    """An infrastructure failure must never fall back to the checkout."""


def installed_runtime(root, mode):
    if mode == "source":
        return None
    manifest = root / "models/manifest.json"
    if mode == "auto":
        data = json.loads(manifest.read_bytes())["files"]
        revision = data["pronunciation.json"]["revision"]
        if re.fullmatch(r"0\.2\.[0-5]", revision):
            return None
    files = {"demo": "demo.sqlite", "manifest": "models/manifest.json"}
    if (root / "runtime/python.exe").is_file():
        kind = "windows-embedded"
        files.update(engine="Samgai.exe", python="runtime/python.exe")
        for name in ("app", "checks", "session", "engine", "router", "materials", "ru"):
            files[name + ".py"] = name + ".py"
    else:
        files.update(engine="Samgai")
        kind = "macos-frozen"
    return dict(
        protocol=1,
        platform=kind,
        files={label: hash_file(root / path) for label, path in files.items()},
    )


class InstalledDialogue:
    """Use a single isolated child. Only fixture controls and input text cross stdin."""

    def __init__(self, root, expected, timeout=125):
        import os
        import queue
        import subprocess

        self.seq = 0
        self.trace = []
        self.timeout = timeout
        self.replies = queue.Queue()
        self.process = None
        self.reference = materials.demo(root)
        self.sandbox = tempfile.TemporaryDirectory()
        windows = expected["platform"] == "windows-embedded"
        cmd = (
            [root / "runtime/python.exe", "-IB", "-X", "utf8", root / "app.py"]
            if windows else [root.parent / "MacOS/Samgai"]
        )
        home = self.sandbox.name
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "LANG", "LC_ALL"
        }}
        env.update(
            PATH=(
                os.path.join(os.environ["SYSTEMROOT"], "System32")
                if windows else "/usr/bin:/bin:/usr/sbin:/sbin"
            ),
            HOME=home, USERPROFILE=home, APPDATA=home, LOCALAPPDATA=home,
            TMPDIR=home, TEMP=home, TMP=home, SAMGAI_HOME=home, SAMGAI_AUDIT="1",
            HF_HOME=home, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1", PYINSTALLER_RESET_ENVIRONMENT="1",
        )
        try:
            self.process = p = subprocess.Popen(
                [*cmd, "--demo", "--probe", "--dialogue-pipe-v1"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                cwd=root, env=env, start_new_session=not windows,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            def receive():
                try:
                    while True:
                        line = p.stdout.readline(1_048_577)
                        if not line or not line.endswith(b"\n"):
                            break
                        self.replies.put(line)
                finally:
                    self.replies.put(None)

            self.reader = threading.Thread(target=receive, daemon=True)
            self.reader.start()
            if self._exchange() != expected:
                raise InstalledFailure("installed dialogue identity mismatch")
        except BaseException:
            self.close(force=True)
            raise

    def _exchange(self, **obj):
        import queue
        try:
            if obj:
                self.seq += 1
                data = json.dumps([self.seq, obj], ensure_ascii=False).encode("utf8")
                if len(data) >= 16384:
                    raise ValueError("message too large")
                self.process.stdin.write(data + b"\n")
                self.process.stdin.flush()
            line = self.replies.get(timeout=self.timeout)
            if line is None:
                raise InstalledFailure("installed dialogue disconnected")
            frame = json.loads(line.decode("utf8"))
            if (not isinstance(frame, list) or len(frame) != 2
                    or type(frame[0]) is not int or frame[0] != self.seq
                    or not isinstance(frame[1], dict)):
                raise InstalledFailure("invalid installed dialogue frame")
            return frame[1]
        except queue.Empty as exc:
            raise InstalledFailure("installed dialogue timeout") from exc
        except (OSError, ValueError) as exc:
            raise InstalledFailure("installed dialogue I/O") from exc

    def begin(self, env, lang):
        from types import SimpleNamespace

        mode = "demo" if env in {*CLOCK, "midnight-rollover"} else env
        state = self._exchange(op="begin", mode=mode, lang=lang)
        if not isinstance(state.get("hello"), str) or state.get("rate") != 0:
            raise InstalledFailure("invalid dialogue reset")
        self.lang, self.hello, self.rate = lang, state["hello"], 0
        # The external evaluator checks citations against the delivered public
        # references. No dialogue, search, clock or model in the checkout is used.
        self.index = SimpleNamespace(d=self.reference, now=None, ms=0)
        return self

    def retry(self, number):
        reply = self._exchange(op="retry", number=bool(number))
        if reply.get("lang") != self.lang or not isinstance(reply.get("answer"), str):
            raise InstalledFailure("invalid retry")
        return reply["answer"]

    def respond(self, question):
        from types import SimpleNamespace

        now = self.index.now
        body = self._exchange(op="turn", question=question, now=now.isoformat() if now else None)
        try:
            self.lang, self.action, self.rate = body["lang"], body["action"], body["rate"]
            self.pos, self.context, self.parts = body["pos"], body["context"], body["parts"]
            self.last = SimpleNamespace(
                source=body["source"], text=body["has_text"], args=tuple(body["candidate_args"])
            )
            self.trace, self.index.ms = body["llm"], body["search_ms"]
            if (
                self.lang not in ("ru", "kk", None)
                or not all(isinstance(x, str) for x in (body["answer"], self.last.source, self.action))
                or not all(type(x) is bool for x in (self.context, self.parts, self.last.text))
                or not all(type(x) in (int, float) for x in (self.rate, self.pos, self.index.ms))
                or not isinstance(self.trace, list)
                or not all(type(x["ms"]) in (int, float) and 0 <= x["score"] <= 1
                           and isinstance(x["action"], str) for x in self.trace)
            ):
                raise ValueError("unexpected response types")
            return body["answer"]
        except (KeyError, ValueError, TypeError) as exc:
            raise InstalledFailure("invalid dialogue response") from exc

    def close(self, force=False):
        import os
        import signal
        import subprocess

        p, self.process = self.process, None
        try:
            if p is None:
                return
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                code = p.wait(timeout=0.2 if force else 5)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    try:
                        subprocess.run(
                            [Path(os.environ["SYSTEMROOT"]) / "System32/taskkill.exe",
                             "/T", "/F", "/PID", str(p.pid)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=5, creationflags=subprocess.CREATE_NO_WINDOW,
                        )
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                else:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                if p.poll() is None:
                    p.kill()
                code = p.wait(timeout=5)
            if getattr(self, "reader", None):
                self.reader.join(2)
            p.stdout.close()
            if code and not force:
                raise InstalledFailure("installed dialogue exited " + str(code))
        finally:
            self.sandbox.cleanup()


def run_case(
    case,
    lang,
    router,
    enc,
    voice,
    wav,
    output,
    generate=False,
    *,
    snapshots=None,
    quick=False,
    speaker_kk=0,
    recordings=None,
):
    env = case["precondition"]
    result = {
        "id": case["id"],
        "group": case["group"],
        "status": "NOT_RUN",
        "steps": [],
    }
    if case["layer"] != "speech":
        result.update(reason="Требуется отдельное испытание " + case["layer"])
        return result
    try:
        with tempfile.TemporaryDirectory() as td:
            native = isinstance(router, InstalledDialogue)
            if native:
                d = router.begin(env, lang)
                index = d.index
                result["dialogue"] = "installed"
            else:
                index = fixture(env, Path(td), enc, snapshots)
                d = session.Dialogue(index, demo=not env.startswith("work-"), router=router)
                d.lang = lang
            for i, step in enumerate(case[lang]):
                index.now = clock(env, i)
                if not d.lang:
                    d.lang = lang
                row = {
                    "input": step["input"],
                    "expected": step["actions"],
                    "sources": step["sources"],
                    "errors": [],
                }
                question = step["input"]
                if voice is not None:
                    rel = Path(lang) / (case["id"] + "-" + str(i + 1) + ".wav")
                    input_lang = step.get("input_lang", step["voice"])
                    if generate:
                        # Ошибка переключения в продукте не должна менять язык
                        # следующей входной записи. На ASR передаётся реальный d.lang.
                        (wav / rel).parent.mkdir(exist_ok=True, parents=True)
                        sid = speaker_kk if input_lang == "kk" else 0
                        row["input_speaker"] = sid
                        row["input_tts"] = voice.tts_engine(input_lang)
                        row["input_reused"] = reuse_recording(
                            recordings.get(rel) if recordings else None,
                            wav / rel,
                            question,
                            row["input_tts"],
                            sid,
                        )
                        if not row["input_reused"]:
                            voice.speak(
                                question,
                                0,
                                threading.Event(),
                                out=wav / rel,
                                lang=input_lang,
                                speaker=sid,
                            )
                    if not (wav / rel).is_file():
                        result.update(
                            status="BLOCKED", reason="Отсутствует " + str(rel)
                        )
                        return result
                    result["steps"].append(row)
                    row["expected_entities"] = entities(step["input"], input_lang)
                    row["actual_entities"] = entities("", input_lang)
                    question = recognize(voice, wav / rel, d.lang, row)
                    if not question:
                        answer = d.retry(row["uncertain_number"]) if native else (
                            d.say(
                                "Повторите номер по словам.",
                                "Нөмірді сөзбен қайталаңыз.",
                            )
                            if row["uncertain_number"]
                            else d.say(
                                session.QUIET,
                                "Сөз түсініксіз. Бос орын пернесін басып, белгіден кейін қайталаңыз.",
                            )
                        )
                        row.update(
                            transcript="",
                            action="retry",
                            lang=d.lang,
                            source="",
                            answer=answer,
                            llm=[],
                            llm_ms=0,
                        )
                        synthesize(voice, output / rel, d, answer, step, row, quick)
                        continue
                    row["actual_entities"] = entities(question, input_lang)
                    if row["actual_entities"] != row["expected_entities"]:
                        row["errors"].append("asr_entity")
                else:
                    result["steps"].append(row)
                index.ms = 0
                if router:
                    router.trace.clear()
                rate = d.rate
                t = time.perf_counter()
                answer = d.respond(question)
                row.update(
                    dialogue_ms=elapsed(t),
                    search_ms=index.ms,
                    transcript=question,
                    action=d.action,
                    lang=d.lang,
                    answer=answer,
                    source=getattr(d, "source", d.last.source),
                )
                if router:
                    row["llm"] = list(router.trace)
                    row["llm_ms"] = sum(x["ms"] for x in router.trace)
                row["errors"].extend(inspect_step(step, d, answer, rate))
                if voice is not None:
                    synthesize(voice, output / rel, d, answer, step, row, quick)
            result["status"] = (
                "FAIL" if any(r["errors"] for r in result["steps"]) else "PASS"
            )
    except InstalledFailure:
        raise
    except (ModuleNotFoundError, FileNotFoundError) as e:
        result.update(status="BLOCKED", reason=str(e))
    except Exception as e:  # noqa: BLE001 - одна ошибка не прерывает другие сценарии
        result.update(status="FAIL", reason=f"{type(e).__name__}: {e}")
    return result


def timing(rows):
    out = {}
    for key in ("asr_ms", "llm_ms", "search_ms", "dialogue_ms", "tts_file_ms"):
        samples = [r[key] for r in rows if r.get(key, 0) > 0]
        if samples:
            item = out[key] = {"first": samples[0], "warm_n": len(samples) - 1}
            warm = sorted(samples[1:])
            if warm:
                item.update(
                    p50=statistics.median(warm),
                    p95=warm[math.ceil(0.95 * len(warm)) - 1],
                )
    return out


def stats(results):
    executed = [c for c in results if c["status"] in ("PASS", "FAIL")]
    rows = [r for c in executed for r in c["steps"]]
    responded = [r for r in rows if "action" in r]
    summary = {s: sum(c["status"] == s for c in results) for s in STATES}
    summary.update(
        understood=sum(r["action"] in r["expected"] for r in responded),
        attempts=len(rows),
        source_correct=sum(
            bool(r["sources"])
            and bool(r.get("source"))
            and "source" not in r["errors"]
            and "spoken_source" not in r["errors"]
            for r in responded
        ),
        source_required=sum(bool(r["sources"]) for r in rows),
        confident_wrong=sum(bool(r["source"]) and bool(r["errors"]) for r in responded),
        sourced_responses=sum(bool(r["source"]) for r in responded),
        confident_text_wrong=sum(
            bool(r["source"])
            and bool(
                set(r["errors"])
                - {
                    "reverse_transcription",
                    "voice_language",
                    "tts_engine",
                }
            )
            for r in responded
        ),
        reverse_mismatch=sum("reverse_transcription" in r["errors"] for r in rows),
        reverse_checked=sum("reverse_text" in r for r in rows),
        unjustified_refusal=sum(
            r["action"] == "refuse" and "refuse" not in r["expected"] for r in responded
        ),
        llm_calls=sum(len(r.get("llm", [])) for r in responded),
        timing_ms=timing(rows),
    )
    for entity in ("number", "surname"):
        inputs = [r for r in rows if r.get("expected_entities", {}).get(entity)]
        summary["asr_" + entity] = {
            "n": len(inputs),
            "errors": sum(
                r["actual_entities"][entity] != r["expected_entities"][entity]
                for r in inputs
            ),
        }
    if any("asr" in r for r in rows):
        summary["independent_asr"] = sum(bool(r.get("independent_asr")) for r in rows)
    return summary


def hash_file(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def fingerprints(args):
    """Attach the actual code and model hashes to a restartable protocol."""
    roots = [
        "acceptance.py",
        "session.py",
        "materials.py",
        "engine.py",
        "ru.py",
        "demo",
    ]
    if args.llm:
        roots.extend(["router.py", "models/runner", "models/llm"])
    if args.wav:
        roots.extend(
            [
                "speech.py",
                "voice_text.py",
                "voice_activation.py",
                "voice_echo.py",
                "models/activation",
                "voice_worker.py",
                "giga.py",
                "voice_vosk.py",
                "voice_models.py",
                "pronunciation.json",
                "models/tts-ru",
                "models/tts-kk",
                "models/asr",
                "models/giga",
                "models/vosk-ru",
                "models/vosk-kk",
            ]
        )
    targets = {
        name: (
            ASSETS
            if name == "demo"
            or name.startswith("models/")
            or name == "pronunciation.json"
            else ROOT
        )
        / name
        for name in roots
    }
    if ASSETS != ROOT:
        targets["installed/demo.sqlite"] = ASSETS / "demo.sqlite"
        targets["installed/manifest"] = ASSETS / "models/manifest.json"
        targets["installed/engine"] = ASSETS / (
            "Samgai" if (ASSETS / "Samgai").is_file() else "Samgai.exe"
        )
    if args.encoder:
        targets["encoder"] = args.encoder
    files = {}
    for label, path in targets.items():
        if path.is_file():
            files[label] = hash_file(path)
        elif path.is_dir():
            for fn in sorted(path.rglob("*")):
                if fn.is_file() and "__pycache__" not in fn.parts:
                    files[label + "/" + fn.relative_to(path).as_posix()] = hash_file(fn)
        else:
            files[label] = None
    return files


def reusable(old, case, lang, wav, output):
    if not old or old["status"] != "PASS" or len(old["steps"]) != len(case[lang]):
        return False
    for n, (row, step) in enumerate(zip(old["steps"], case[lang]), 1):
        if row["input"] != step["input"] or row["errors"]:
            return False
        if wav:
            rel = Path(lang) / f"{case['id']}-{n}.wav"
            for path, key in (
                (wav / rel, "input_sha256"),
                (output / rel, "output_sha256"),
            ):
                if not path.is_file() or hash_file(path) != row.get(key):
                    return False
    return True


def suite_flags(args):
    """Preserve the original protocol signatures for every earlier series."""
    flags = {
        "independent": args.independent,
        "unseen": args.unseen,
        "fresh": args.fresh,
    }
    for name in ("fresh_v3", "fresh_v4", "fresh_v5", "fresh_v6", "fresh_v7", "fresh_v8"):
        if getattr(args, name, False):
            flags[name] = True
    return flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    global ASSETS
    parser.add_argument("--llm", action="store_true")
    parser.add_argument(
        "--dialogue", choices=("auto", "installed", "source"), default="auto",
        help="Движок диалога. При --installed для 0.2.7 используется процесс поставки.",
    )
    parser.add_argument(
        "--installed",
        type=Path,
        help="Проверить собственный распакованный Samgai.app или папку Samgai с EXE",
    )
    suites = parser.add_mutually_exclusive_group()
    suites.add_argument("--independent", action="store_true")
    suites.add_argument(
        "--unseen", action="store_true", help="Финальный набор tests/unseen.json"
    )
    parser.add_argument(
        "--only", help="Частичная проверка по списку кодов через запятую"
    )
    parser.add_argument(
        "--lang", choices=("ru", "kk"), help="Частичная проверка одного языка"
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="Проверка WAV без обратного ASR. Неполный протокол",
    )
    parser.add_argument("--encoder", type=Path)
    parser.add_argument(
        "--wav", type=Path, help="Входы ru/S001-1.wav, kk/S001-1.wav и т. д."
    )
    parser.add_argument("--origin", choices=("synthetic", "human"))
    parser.add_argument("--asr", choices=("giga-vosk", "vosk", "faster-whisper-small"))
    parser.add_argument(
        "--reuse-inputs",
        nargs=2,
        type=Path,
        metavar=("REPORT", "DIR"),
        help="Перенести проверенные синтетические WAV из прошлого запуска в новый каталог",
    )
    parser.add_argument(
        "--synthesize",
        action="store_true",
        help="Создать синтетические входы в новом каталоге --wav",
    )
    parser.add_argument("--output", type=Path, default=ROOT / "build/acceptance.json")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Продолжить по хешам исходников, моделей, набора и WAV",
    )
    suites.add_argument(
        "--fresh", action="store_true", help="Отдельная серия tests/fresh-v2.json"
    )
    suites.add_argument(
        "--fresh-v3", action="store_true", help="Отдельная серия tests/fresh-v3.json"
    )
    suites.add_argument(
        "--fresh-v4", action="store_true", help="Отдельная серия tests/fresh-v4.json"
    )
    suites.add_argument(
        "--fresh-v5", action="store_true", help="Отдельная серия tests/fresh-v5.json"
    )
    suites.add_argument(
        "--fresh-v6", action="store_true", help="Отдельная серия tests/fresh-v6.json"
    )
    suites.add_argument(
        "--fresh-v7", action="store_true", help="Отдельная серия tests/fresh-v7.json"
    )
    suites.add_argument(
        "--fresh-v8", action="store_true", help="Отдельная серия tests/fresh-v8.json"
    )
    args = parser.parse_args()
    runtime = None
    if args.dialogue == "installed" and not args.installed:
        parser.error("--dialogue installed требует --installed")
    if args.installed:
        import os

        from models import verify

        ASSETS = args.installed.resolve()
        if ASSETS.suffix == ".app":
            ASSETS = ASSETS / "Contents/Resources"
        verify(ASSETS / "models")
        runtime = installed_runtime(ASSETS, args.dialogue)
        args.encoder = ASSETS / "models/semantic"
        args.llm = True
    if args.wav and not (args.origin and args.llm):
        parser.error("Для WAV нужны --origin synthetic|human и --llm")
    if args.asr and not args.wav:
        parser.error("Укажите каталог --wav для проверки ASR")
    if args.quick and not args.wav:
        parser.error("--quick применим только к WAV")
    if args.reuse_inputs and not args.synthesize:
        parser.error("--reuse-inputs требует --synthesize и нового каталога --wav")
    if args.synthesize and (
        not args.wav
        or args.origin != "synthetic"
        or (args.wav.exists() and not args.resume)
    ):
        parser.error(
            "Для --synthesize укажите --origin synthetic и новый каталог --wav"
        )
    flags = suite_flags(args)
    digest, cases = load_cases(**flags)
    if args.only is not None:
        selected = {s.strip() for s in args.only.split(",")}
        invalid = selected - {c["id"] for c in cases}
        if invalid:
            parser.error("Неизвестные сценарии " + ", ".join(sorted(invalid)))
        cases = [c for c in cases if c["id"] in selected]
    langs = (args.lang,) if args.lang else ("ru", "kk")
    partial = bool(args.quick or args.lang or args.only)
    dst = args.output
    dst.parent.mkdir(parents=True, exist_ok=True)
    output = dst.with_suffix(".audio")
    if args.wav and (args.wav.resolve() == output.resolve()):
        parser.error("Входной и выходной каталоги WAV должны различаться")
    report = {
        "sha256": digest,
        "level": "wav" if args.wav else "text",
        "llm": args.llm,
        "origin": args.origin,
        "asr": args.asr,
        **flags,
        "partial": partial,
        "quick": args.quick,
        "only": args.only,
        "lang": args.lang,
        "generated": args.synthesize,
        "files": fingerprints(args),
        "summary": {},
        "results": {lang: [] for lang in langs},
    }
    if args.installed:
        report["dialogue_runtime"] = runtime or {"platform": "source"}
    previous = {}
    recordings = None
    if args.reuse_inputs:
        source, folder = args.reuse_inputs
        if source.resolve() == dst.resolve() or folder.resolve() == args.wav.resolve():
            parser.error(
                "Для повторной проверки укажите другой протокол и каталог --wav"
            )
        recordings = reference_audio(source, folder, digest, report["files"])
        report["fixture_protocol_sha256"] = hash_file(source)
    if args.resume and dst.exists():
        previous = json.loads(dst.read_bytes())
        if any(
            previous.get(k) != v
            for k, v in report.items()
            if k not in ("summary", "results")
        ):
            parser.error(
                "Изменилась версия компонентов или набор. Требуется новый протокол."
            )
    if args.synthesize:
        marker = args.wav / ".samgai-synthetic"
        if args.wav.exists():
            if not marker.is_file() or marker.read_text() != digest:
                parser.error("Неверная папка синтетических примеров")
        else:
            args.wav.mkdir(parents=True)
            marker.write_text(digest)
    router = voice = enc = None

    def save():
        tmp = dst.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        tmp.replace(dst)

    try:
        if runtime:
            router = InstalledDialogue(ASSETS, runtime)
        else:
            if args.llm:
                from router import Router

                router = TraceRouter(Router(ASSETS / "models", timeout=90))
            if args.encoder:
                enc = engine.Encoder(args.encoder)
        if args.wav:
            from speech import Voice

            voice = Voice(ASSETS)
            if args.installed:
                import subprocess

                def packaged_worker():
                    cmd = (
                        [
                            ASSETS / "runtime/python.exe",
                            "-IB",
                            "-X",
                            "utf8",
                            ASSETS / "app.py",
                        ]
                        if os.name == "nt"
                        else [ASSETS / "Samgai"]
                    )
                    return subprocess.Popen(
                        [*cmd, "--voice-worker"],
                        cwd=ASSETS,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )

                voice._process._spawn = packaged_worker
            voice.allowed = True
            if args.asr:
                voice.engine = args.asr
        snapshots = {}
        for lang in langs:
            results = report["results"][lang]
            cached = {c["id"]: c for c in previous.get("results", {}).get(lang, [])}
            for case in cases:
                old = cached.get(case["id"])
                if reusable(old, case, lang, args.wav, output):
                    results.append(old)
                    continue
                results.append(
                    run_case(
                        case,
                        lang,
                        router,
                        enc,
                        voice,
                        args.wav,
                        output,
                        args.synthesize,
                        snapshots=snapshots,
                        quick=args.quick,
                        speaker_kk=1 if args.unseen else (2 if args.independent else 0),
                        recordings=recordings,
                    )
                )
                if args.wav or args.llm or len(results) % 10 == 0:
                    save()
            report["summary"][lang] = stats(results)
            print(
                lang,
                json.dumps(report["summary"][lang], ensure_ascii=False),
                flush=True,
            )
            save()
    finally:
        try:
            if voice:
                voice.close()
        finally:
            if router:
                router.close()
    if any(
        s["FAIL"] or s["BLOCKED"] or (args.llm and not s["llm_calls"])
        for s in report["summary"].values()
    ):
        return 1
    return 2 if partial or any(s["NOT_RUN"] for s in report["summary"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
