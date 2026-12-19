"""Offline test of the delivered application. Only controlled public demo examples."""

import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

from models import verify, sha
from materials import Store, demo, export_bundle, import_bundle
from engine import Index, Encoder
from router import Router
from session import Dialogue
from speech import Voice, load_wav, check_audio

QUESTIONS = {
    "ru": [
        ("Мне нужен адрес участка сто двадцать три", "город"),
        ("В Янтарске", "Лунная"),
        ("Назови источник", "запись 2"),
        ("Какие кандидаты зарегистрированы", "Данияр"),
        ("А первый", "Алина"),
        ("Қазақша жауап беріңіз", "Қазақ"),
        ("Екіншісі ше", "Данияр"),
        ("Ответь по-русски", "Русский"),
        ("Повтори", "Данияр"),
    ],
    "kk": [
        ("Жүз жиырма үш нөмірлі учаске қайда", "қала"),
        ("Бірінші", "Облачная"),
        ("Дереккөзді атаңыз", "жазба 1"),
        ("Кандидаттар тізімін оқыңыз", "Данияр"),
        ("Екіншісі ше", "Данияр"),
    ],
}
SPOKEN = {
    "ru": [
        ("Кто выдаёт наушники?", "сотрудник", "статья 2-1"),
        ("Назови источник.", "статья 2-1", "статья 2-1"),
        ("Где можно попить воды?", "питьевая вода", "статья 4"),
    ],
    "kk": [
        ("Құлаққапты кім береді?", "қызметкері", "2-1-бап"),
        ("Дереккөзді атаңыз.", "2-1-бап", "2-1-бап"),
        ("Қайдан су ішуге болады?", "ауызсу", "4-бап"),
    ],
}


def spoken(voice, ix, router, lang, target):
    target.mkdir(parents=True, exist_ok=True)
    session = Dialogue(ix, True, router)
    session.lang = lang
    records = []
    for i, (q, expected, origin) in enumerate(SPOKEN[lang], 1):
        wav = target / f"{i}-question.wav"
        response = target / f"{i}-answer.wav"
        # Fixed synthetic stimuli, generated from plain questions only. The
        # answer, provenance, action and its audio are recomputed every time.
        fixture = voice.root / "demo" / "audio" / lang / f"input-{i + 4:02d}.wav"
        if not fixture.is_file():
            raise ValueError("missing diagnostic WAV " + lang)
        shutil.copyfile(fixture, wav)
        check_audio(wav)
        pcm = load_wav(wav)
        start = time.perf_counter()
        result = voice.transcribe(pcm, lang)
        asr = time.perf_counter()
        calls = router.calls
        answer = (
            session.respond(result.text)
            if result.text and not result.uncertain_number
            else ""
        )
        search = time.perf_counter()
        if (
            not answer
            or expected not in answer
            or origin not in session.last.source
            or session.lang != lang
            or (i != 2 and calls == router.calls)
        ):
            raise ValueError(
                f"ASR / dialogue {lang} {i}: {result.text!r} => {answer!r}"
            )
        voice.speak(answer, session.rate, threading.Event(), response, lang)
        finish = time.perf_counter()
        duration = check_audio(response)
        records.append(
            dict(
                input=wav.name,
                output=response.name,
                synthetic=True,
                question=q,
                transcript=result.text,
                asr=result.engine,
                lang=lang,
                action=session.action,
                source=session.last.source,
                answer=answer,
                model_calls=router.calls - calls,
                duration_s=duration,
                asr_s=asr - start,
                lookup_with_llm_s=search - asr,
                tts_file_s=finish - search,
                sha256=[sha(wav), sha(response)],
            )
        )
        print("WAV", lang, result.text, answer, flush=True)
        (target / "protocol.json").write_text(
            json.dumps(records, ensure_ascii=False, indent=2), encoding="utf8"
        )


def check_isolation(voice, ix, router, lang, samples):
    """Supplemental S091 symptom check only. Network isolation needs a system monitor."""
    directory = samples / lang
    directory.mkdir(parents=True, exist_ok=True)
    q, ref = (
        ("Адрес участка сорок пять", "запись 3")
        if lang == "ru"
        else ("Қырық бесінші учаскенің мекенжайы қандай?", "жазба 3")
    )
    inp = directory / "S091-input.wav"
    out = directory / "S091-output.wav"
    voice.speak(q, 0, threading.Event(), inp, lang)
    check_audio(inp)
    r = voice.transcribe(load_wav(inp), lang)
    d = Dialogue(ix, True, router)
    d.lang = lang
    if r.text and not r.uncertain_number:
        answer = d.respond(r.text)
    else:
        answer = d.say("Повторите номер по словам.", "Нөмірді сөзбен қайталаңыз.")
    voice.speak(answer, 0, threading.Event(), out, lang)
    duration = check_audio(out)
    ok = (
        ref in d.last.source
        and "Кораблей" in answer
        and "5" in answer
        and d.action == "find_precinct"
    )
    row = dict(
        id="S091",
        query=q,
        asr=r.text,
        answer=answer,
        source=d.last.source,
        duration_s=duration,
        content_ok=ok,
        synthetic=True,
        external_network_monitor=False,
    )
    print("S091", lang, row, flush=True)
    (directory / "S091.json").write_text(
        json.dumps(row, ensure_ascii=False, indent=2), encoding="utf8"
    )
    if not ok:
        raise ValueError(
            "S091 " + lang + " — адрес не подтверждён / мекенжай расталмады"
        )


def probe(root, strict=True, samples=None):
    start = time.perf_counter()
    root = Path(root)
    verify(root / "models", None if strict else {"llm", "runner"})
    if (root / "pronunciation.json").read_bytes() != (
        root / "models/pronunciation.json"
    ).read_bytes():
        raise ValueError("pronunciation.json")
    db = root / "demo.sqlite"
    if not db.is_file():
        raise ValueError("demo.sqlite")
    enc = Encoder(root / "models/semantic") if strict else None
    router = Router(root / "models", timeout=90)
    voice = Voice(root)
    voice.allowed = strict
    try:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "демо база.sqlite"
            shutil.copyfile(db, path)
            try:
                store = Store(path)
                version, data, blob = store.load()
            except Exception as error:
                raise ValueError(
                    "demo.sqlite: индекс бүлінген / повреждён индекс"
                ) from error
            if not version or data != demo(root):
                raise ValueError("demo.sqlite:data")
            if strict and not blob:
                raise ValueError("demo.sqlite:vectors")
            ix = Index(store, enc)
            if strict and ix.v != version:
                raise ValueError("demo.sqlite:encoder")
            print("INDEX_READY_S", round(time.perf_counter() - start, 3), flush=True)
            for lang, questions in QUESTIONS.items():
                if strict and samples:
                    check_isolation(voice, ix, router, lang, samples)
                d = Dialogue(ix, True, router)
                d.lang = lang
                for q, word in questions:
                    response = d.respond(q)
                    if word not in response:
                        raise ValueError("dialogue " + lang + " " + q + " " + response)
                    print(lang, q, response, d.last.source, flush=True)
                if d.lang != lang:
                    raise ValueError("locale")
                if strict:
                    spoken(voice, ix, router, lang, (samples or Path(td)) / lang)
                d.respond("Әңгімені аяқтаңыз")
                if d.lang or d.parts or d.last.source or router.worker or d.context:
                    raise ValueError("reset")
            if router.calls < 6:
                raise ValueError("Qwen")
            bundle = Path(td) / "Обновление.json"
            data["number"] = "45"
            key = export_bundle(bundle, "demo", data, td)
            updated = Index(store, enc, import_bundle(bundle, "demo", td, key))
            reloaded = Index(Store(path), enc)
            if (
                updated.v == version
                or reloaded.v != updated.v
                or reloaded.d["number"] != "45"
            ):
                raise ValueError("transfer")
            restored = Index(store, enc, store.load(True)[1])
            if restored.d != demo(root):
                raise ValueError("rollback")
            print("UPDATE REOPEN ROLLBACK OK", flush=True)
    finally:
        router.close()
        voice.close()


def check(root, partial, samples=None):
    import sys

    if "--dialogue-pipe-v1" in sys.argv[1:]:
        if not partial or samples is not None or sorted(sys.argv[1:]) != [
            "--demo", "--dialogue-pipe-v1", "--probe"
        ]:
            return 2
        return dialogue_probe(Path(root), sys.stdin.buffer, sys.stdout.buffer)
    try:
        probe(root, not partial, samples)
        import sys

        if sys.platform == "darwin":
            import resource

            print(
                "RSS_SELF_BYTES",
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "RSS_CHILD_MAX_BYTES",
                resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            )
        print("TEXT ONLY" if partial else "SELF-CHECK OK")
        return 0
    except Exception as e:
        print("FAIL", type(e).__name__, str(e))
        return 1


# Test-only, private standard streams. No visitors, paths, source scripts,
# expected answers, arbitrary SQL or admin operations enter this protocol.
def _dialogue_identity(root):
    import sys
    import engine
    import materials
    import router
    import session

    root = root.resolve()
    exe = Path(sys.executable).resolve()
    files = {"manifest": "models/manifest.json", "demo": "demo.sqlite"}
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        location = Path(sys._MEIPASS).resolve()
        if location != root / "_internal" or exe != root / "Samgai":
            raise ValueError("unexpected macOS runtime")
        kind = "macos-frozen"
        files["engine"] = "Samgai"
    elif sys.platform == "win32" and sys.flags.isolated:
        location = root
        if exe != root / "runtime/python.exe":
            raise ValueError("unexpected Windows runtime")
        kind = "windows-embedded"
        files.update(engine="Samgai.exe", python="runtime/python.exe")
        for name in ("app", "checks", "session", "engine", "router", "materials", "ru"):
            files[name + ".py"] = name + ".py"
    else:
        raise ValueError("installed runtime required")
    for module in (sys.modules[__name__], engine, materials, router, session):
        if not Path(module.__file__).resolve().is_relative_to(location):
            raise ValueError("unexpected module origin")
    return {
        "protocol": 1,
        "platform": kind,
        "files": {label: sha(root / rel) for label, rel in files.items()},
    }


class _MeasuredIndex(Index):
    now = None
    ms = 0

    def answer(self, *args, **kwargs):
        if self.now is not None:
            kwargs["now"] = self.now
        start = time.perf_counter()
        try:
            return super().answer(*args, **kwargs)
        finally:
            self.ms += round((time.perf_counter() - start) * 1000, 3)


class _MeasuredRouter(Router):
    def route(self, *args, **kwargs):
        start = time.perf_counter()
        result = super().route(*args, **kwargs)
        self.trace.append(dict(action=result.name, score=result.confidence,
                               ms=round((time.perf_counter() - start) * 1000, 3)))
        return result


class _DialogueProbe:
    """One fresh dialogue and private fixture per case, shared immutable snapshots."""

    def __init__(self, root, directory):
        self.root = root
        self.directory = directory
        self.encoder = None
        self.router = _MeasuredRouter(root / "models", timeout=90)
        self.current = None
        self.snapshots = {}

    def begin(self, mode, lang):
        from materials import empty

        if lang not in ("ru", "kk") or mode not in (
            "demo", "work-expired", "work-empty", "conflicting-editions"
        ):
            raise ValueError("invalid fixture")
        if self.encoder is None:
            self.encoder = Encoder(self.root / "models/semantic")
        self.current = None
        path = self.directory / "index.sqlite"
        path.unlink(missing_ok=True)
        if mode in self.snapshots:
            path.write_bytes(self.snapshots[mode])
            index = _MeasuredIndex(Store(path), self.encoder)
        else:
            data = empty() if mode == "work-empty" else demo(self.root)
            if mode == "demo":
                shutil.copyfile(self.root / "demo.sqlite", path)
                store = Store(path)
                version, actual, blob = store.load()
                if not version or actual != data or not blob:
                    raise ValueError("invalid packaged demo")
                index = _MeasuredIndex(store, self.encoder)
                if index.v != version:
                    raise ValueError("packaged encoder mismatch")
            else:
                if mode == "work-expired":
                    data.pop("demo_date", None)
                    for item in data["materials"]:
                        item.update(start="2026-01-01", end="2026-01-02")
                if mode == "conflicting-editions":
                    for item in list(data["materials"]):
                        if item["type"] == "law":
                            data["materials"].append(dict(
                                item, id="conflict." + item["lang"],
                                pair="conflict", edition="2026-04-01",
                            ))
                index = _MeasuredIndex(Store(path), self.encoder, new=data)
            self.snapshots[mode] = path.read_bytes()
        self.current = Dialogue(index, demo=not mode.startswith("work-"), router=self.router)
        self.current.lang = self.lang = lang
        return {"hello": self.current.hello, "rate": self.current.rate}

    def handle(self, cmd):
        from datetime import datetime
        from session import QUIET

        if not isinstance(cmd, dict):
            raise ValueError("object required")
        op = cmd.get("op")
        fields = set(cmd)
        if op == "ping" and fields == {"op"}:
            return {"ok": True}
        if op == "begin" and fields == {"op", "mode", "lang"}:
            return self.begin(cmd["mode"], cmd["lang"])
        d = self.current
        if d is None:
            raise ValueError("begin first")
        if not d.lang:
            d.lang = self.lang
        if op == "retry" and fields == {"op", "number"} and type(cmd["number"]) is bool:
            answer = (
                d.say("Повторите номер по словам.", "Нөмірді сөзбен қайталаңыз.")
                if cmd["number"] else
                d.say(QUIET, "Сөз түсініксіз. Бос орын пернесін басып, белгіден кейін қайталаңыз.")
            )
            return {"answer": answer, "lang": d.lang}
        if op != "turn" or fields != {"op", "question", "now"}:
            raise ValueError("bad command")
        question = cmd["question"]
        if not isinstance(question, str) or not 0 < len(question) <= 2048:
            raise ValueError("invalid question")
        now = cmd["now"]
        if now is not None:
            now = datetime.fromisoformat(now)
            if now.tzinfo is None:
                raise ValueError("timezone required")
        d.index.now, d.index.ms = now, 0
        self.router.trace = []
        answer = d.respond(question)
        return {
            "answer": answer, "lang": d.lang, "action": d.action,
            "source": d.last.source, "has_text": bool(d.last.text),
            "candidate_args": list(d.last.args) if d.action == "list_candidates" else [],
            "context": bool(d.context), "parts": bool(d.parts),
            "pos": d.pos, "rate": d.rate, "search_ms": d.index.ms,
            "llm": self.router.trace,
        }


def dialogue_probe(root, source, target):
    """Strict JSON lines. Invalid input closes the service without echoing it."""
    def emit(sequence, body):
        raw = json.dumps([sequence, body], allow_nan=False, ensure_ascii=False).encode("utf8")
        target.write(raw + b"\n")
        target.flush()

    try:
        identity = _dialogue_identity(root)
        verify(root / "models", {"llm", "runner", "semantic"})
        with tempfile.TemporaryDirectory() as tmp:
            service = _DialogueProbe(root, Path(tmp))
            try:
                emit(0, identity)
                number = 1
                while True:
                    raw = source.readline(16385)
                    if not raw:
                        return 0
                    if len(raw) > 16384 or not raw.endswith(b"\n"):
                        raise ValueError("invalid line")
                    frame = json.loads(raw.decode("utf8"))
                    if (not isinstance(frame, list) or len(frame) != 2
                            or type(frame[0]) is not int or frame[0] != number):
                        raise ValueError("invalid sequence")
                    emit(number, service.handle(frame[1]))
                    number += 1
            finally:
                service.router.close()
    except Exception as exc:
        emit(-1, {"error": type(exc).__name__})
        return 1
