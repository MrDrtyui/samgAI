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
