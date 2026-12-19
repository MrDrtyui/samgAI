"""Synthetic controls for the protocol only. No speech worker or live dialogue."""
import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest import mock
import zipfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from corpus import HERE, IDS, Invalid, LANGS, digest, json_bytes, sha
from protocol import (
    APPROVED, EMPTY, HEAD_HASHES, LOCK, PARTS, Sink, checked, decision, load_plan,
    receipt, save, sha_text,
)

# Only stock UI templates. Never include source or decoded utterances in these tests.
REFUSE = {
    "ru": "Я не нашёл подтверждённого ответа в материалах участка. Обратитесь к сотруднику комиссии.",
    "kk": "Расталған жауап табылмады. Комиссия қызметкеріне жүгініңіз.",
}
REPEAT = {
    "ru": "Не удалось разобрать речь. Говорите после сигнала в тихом месте. Повторите, нажав пробел.",
    "kk": "Сөз түсініксіз. Бос орын пернесін басып, белгіден кейін қайталаңыз.",
}
NUMBER = {"ru": "Повторите весь вопрос и уточните, что означает номер, или нажмите F10 для ввода вопроса.", "kk": "Сұрақты толық қайталап, нөмірдің нені білдіретінін айтыңыз немесе сұрақты теру үшін F10 пернесін басыңыз."}
MARKER = "__private_marker__"
PLAN = load_plan()
KEYS = {k: sha_text(k) for k in HEAD_HASHES}
KEYS["selection_sha256"] = LOCK


def state(code, **changes):
    d = NS(lang=code, action="refuse", last=NS(source="", text=True, args=()),
           parts=True, rate=0, pos=0, context=False, trace=[])
    d.__dict__.update(changes)
    return d


def ok_row(item, lang):
    return dict(
        id=item["id"], input_frames=item["frames"], wav_sha256=item["wav_sha256"],
        input_pcm_sha256=item["pcm_sha256"], asr="giga-vosk/ctc",
        asr_sha256=sha_text(MARKER), asr_words=1, asr_calls=1, uncertain_number=0,
        dialogue_turns=1, retry_calls=0, had_context=0, had_source=0, llm_calls=1,
        status="PASS", reply_sha256=APPROVED["PASS"][lang], tts_rate=22050, tts_calls=2,
        tts_frames=5000, tts_pcm_sha256=digest(b"sample"), reset=1,
    )


def complete():
    return {lang: [ok_row(PLAN[lang][number], lang) for number in IDS] for lang in LANGS}


class Protocol(unittest.TestCase):
    def test_decisions(self):
        for code in LANGS:
            h = NS(text=MARKER, lang=code, uncertain_number=False, engine="giga-vosk/agreement")
            answer = REFUSE[code]
            d = state(code)
            self.assertEqual(decision(code, h, d, answer, False, 1), "PASS")
            self.assertEqual(decision(code, h, d, answer + "!", False, 1), "FAIL_REPLY")
            self.assertEqual(decision(code, h, d, answer, False, 0), "FAIL_ASR_BYPASS")
            self.assertEqual(decision(code, h, d, NUMBER[code], True, 1), "FAIL_REPLY")
            for patch, result in [
                (dict(last=NS(source=MARKER, text=True, args=())), "FAIL_CONTENT"),
                (dict(last=NS(source="", text=True, args=(1,))), "FAIL_CONTENT"),
                (dict(action="list_candidates"), "FAIL_CONTENT"),
                (dict(context=True), "FAIL_CONTEXT"),
                (dict(action="repeat"), "FAIL_COMMAND"),
                (dict(action="clarify"), "FAIL_ACTION"),
                (dict(parts=False), "FAIL_ACTION"),
                (dict(lang=None), "FAIL_LANGUAGE"),
            ]:
                self.assertEqual(decision(code, h, state(code, **patch), answer, False, 1), result)
            h.text = ""
            self.assertEqual(decision(code, h, d, REPEAT[code], True, 1), "RETRY_SPEECH")
            h.uncertain_number = True
            self.assertEqual(decision(code, h, d, NUMBER[code], True, 1), "RETRY_NUMBER")

    def test_reject_unsafe_rows(self):
        for fields in (
            {"text": MARKER}, {"asr": "vosk"}, {"asr": "MFCC-DTW"}, {"asr_calls": 0},
            {"asr": "giga-vosk/conflict"}, {"asr_words": 0}, {"tts_frames": 0}, {"tts_calls": 1},
            {"tts_pcm_sha256": EMPTY}, {"tts_rate": 16000}, {"reset": False},
            {"input_pcm_sha256": EMPTY}, {"status": MARKER}, {"reply_sha256": EMPTY},
            {"had_source": 1}, {"had_context": 1}, {"uncertain_number": 1},
            {"llm_calls": False}, {"asr_sha256": MARKER}, {"id": 1},
        ):
            with self.subTest(keys=list(fields)), self.assertRaises(Invalid):
                group = complete()
                group["ru"][0].update(fields)
                receipt(KEYS, group, PLAN)
        group = complete()
        group["kk"].append(group["kk"][0])
        with self.assertRaises(Invalid):
            receipt(KEYS, group, PLAN)

    def test_resume_and_verify(self):
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            path = Path(folder) / "mock.json"
            rows = complete()
            save(path, receipt(KEYS, rows, PLAN))
            self.assertEqual(checked(path, KEYS, PLAN, True)["status"], "PASS")
            raw = path.read_bytes()
            self.assertNotIn(MARKER.encode(), raw)
            for key in HEAD_HASHES:
                with self.assertRaises(Invalid):
                    checked(path, {**KEYS, key: EMPTY}, PLAN, True)
            for key in ("archive_sha256", "manifest_sha256", "driver_sha256", "seal_sha256"):
                bad = json.loads(raw)
                bad[key] = EMPTY
                save(path, bad)
                with self.assertRaises(Invalid):
                    checked(path, KEYS, PLAN, True)
            for bad in (b'{"status":"PASS",'+raw[1:], b'{"extra":0,'+raw[1:], raw+b"\n"):
                path.write_bytes(bad)
                with self.assertRaises(Invalid):
                    checked(path, KEYS, PLAN, True)
            rows["kk"].pop()
            save(path, receipt(KEYS, rows, PLAN))
            self.assertEqual(checked(path, KEYS, PLAN)["status"], "INCOMPLETE")
            with self.assertRaises(Invalid):
                checked(path, KEYS, PLAN, True)

    def test_retry_never_passes(self):
        rows = complete()
        rows["ru"][0].update(
            asr="giga-vosk/conflict", uncertain_number=1, asr_words=0,
            asr_sha256=EMPTY, dialogue_turns=0, llm_calls=0, retry_calls=1,
            status="RETRY_NUMBER", reply_sha256=APPROVED["RETRY_NUMBER"]["ru"], tts_calls=1,
        )
        doc = receipt(KEYS, rows, PLAN)
        self.assertEqual(doc["summary"]["ru"]["PASS"], 9)
        self.assertEqual(doc["status"], "RETRY")
        rows["kk"][0].update(status="FAIL_CONTENT", had_source=1, tts_rate=0, tts_calls=0,
                             tts_frames=0, tts_pcm_sha256=EMPTY, reply_sha256=sha_text(MARKER))
        doc = receipt(KEYS, rows, PLAN)
        self.assertEqual(doc["status"], "FAIL")
        self.assertEqual(doc["summary"]["kk"]["tts_checked"], 9)

    def test_pcm(self):
        sink = Sink()
        sink.parts = ["a", "b"]
        x = np.ones(3000, dtype="<f4") * .01
        for data, sr, spoken in [
            (x, 22050, "b"), (x*.0, 22050, "a"), (x * np.nan, 22050, "a"),
            (x, 8000, "a"), (x[:100], 22050, "a"), (x*101, 22050, "a"),
        ]:
            with self.assertRaises(Invalid):
                sink.capture(data, sr, spoken)
        sink.capture(x, 22050, "a")
        with self.assertRaises(Invalid):
            sink.finish(True)
        sink.capture(x, 22050, "b")
        self.assertEqual(sink.finish(True)["tts_frames"], 6000)

    def test_archive(self):
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            path = Path(tmp) / "mock.zip"
            files = {"MacOS/Samgai": b"launcher", "Resources/models/manifest.json": b"manifest"}
            with zipfile.ZipFile(path, "w") as z:
                for name, raw in files.items():
                    z.writestr("Samgai.app/Contents/" + name, raw)
            record = dict(bytes=path.stat().st_size, sha256=sha(path))
            expected = {name: digest(raw) for name, raw in files.items()}
            run.archive_binding(path, record, expected)
            for name in (*files, "missing"):
                with self.assertRaises(Invalid):
                    run.archive_binding(path, record, {**expected, name: EMPTY})
            with self.assertRaises(Invalid):
                run.archive_binding(path, {**record, "sha256": EMPTY}, expected)

    def test_app_and_manifest_binding(self):
        # Tiny archive, inert data, fake verifier. There is no executable in this fixture.
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            base = Path(tmp)
            app = base / "Samgai.app"
            contents = app / "Contents"
            resources = contents / "Resources"
            (contents / "MacOS").mkdir(parents=True)
            (resources / "models").mkdir(parents=True)
            (base / "dist/release").mkdir(parents=True)
            (base / "evidence").mkdir()
            for name in run.SOURCE:
                (base / name).write_bytes(b"mock")
            files = {k: dict(sha256=v) for k, v in run.ASR_MODELS.items()}
            files["pronunciation.json"] = dict(revision="0.2.8", sha256=digest(b"dict"))
            content = {
                "Info.plist": run.plistlib.dumps(dict(CFBundleShortVersionString="0.2.8")),
                "MacOS/Samgai": b"launcher", "Resources/Samgai": b"engine",
                "Resources/validation": b"mock", "Resources/demo.sqlite": b"demo",
                "Resources/models/manifest.json": json_bytes(dict(files=files)),
                "Resources/pronunciation.json": b"dict",
            }
            package = base / "dist/release" / run.ZIP
            with zipfile.ZipFile(package, "w") as z:
                for rel, raw in content.items():
                    (contents / rel).write_bytes(raw)
                    z.writestr("Samgai.app/Contents/" + rel, raw)
            installed = dict(demo=digest(b"demo"), engine=digest(b"engine"),
                             manifest=sha(resources / "models/manifest.json"))
            info = dict(bytes=package.stat().st_size, sha256=sha(package),
                        demo_sha256=installed["demo"], runtime_sha256=installed["engine"],
                        manifest_sha256=installed["manifest"])
            save(base / "evidence/archives.json", {run.ZIP: info})
            expected = dict(protocol=1, platform="macos-frozen", files=installed)
            driver = NS(installed_runtime=lambda root, mode: expected)
            models = NS(verify=mock.Mock(return_value=True))
            with mock.patch.object(run, "ROOT", base), \
                 mock.patch.object(run.sys, "platform", "darwin"), \
                 mock.patch.object(run.platform, "machine", return_value="arm64"), \
                 mock.patch.object(run.subprocess, "run"):
                saved, identity = run.identity(app, driver, models)
                self.assertEqual(saved, expected)
                self.assertEqual(set(identity), HEAD_HASHES)
                models.verify.assert_called_once_with(resources / "models")
                for key in ("engine", "demo", "manifest"):
                    with mock.patch.dict(installed, {key: EMPTY}), self.assertRaises(Invalid):
                        run.identity(app, driver, models)
                for key in run.ASR_MODELS:
                    with mock.patch.dict(files[key], {"sha256": EMPTY}):
                        save(resources / "models/manifest.json", dict(files=files))
                        with self.assertRaisesRegex(Invalid, "ASR_WEIGHTS"):
                            run.identity(app, driver, models)

    def test_worker_protocol(self):
        pcm = b"input"
        pkt = dict(op="asr", engine="giga-vosk", lang="ru")
        for change, route, data in [
            (dict(lang="kk"), "giga-vosk/ctc", pcm), (dict(hints="s"), "giga-vosk/vosk", pcm),
            (dict(engine="vosk"), "giga-vosk/ctc", pcm), ({}, "vosk", pcm),
            ({}, "giga-vosk", pcm), ({}, "giga-vosk/agreement", pcm+b"!"),
        ]:
            observed = run.Requests("ru", digest(pcm), Sink())
            request = observed.observe(lambda *a: (dict(engine=route), b""))
            with self.assertRaises(Invalid):
                request({**pkt, **change}, None, data)
        observed = run.Requests("ru", digest(pcm), Sink())
        request = observed.observe(lambda *a: (dict(engine="giga-vosk/vosk"), b""))
        request(pkt, None, pcm)
        self.assertEqual(observed.route, "giga-vosk/vosk")
        with self.assertRaises(Invalid):
            request(pkt, None, pcm)

    def test_checkpoint_does_not_repeat_previous_trials(self):
        plan = copy.deepcopy(PLAN)
        x = np.array([0.03] * 9000, dtype="<f4")
        for group in plan.values():
            for item in group.values():
                item.update(wav_sha256=digest(b"wav"), pcm_sha256=digest(x.tobytes()), frames=len(x))
        selected = {l: {n: (n, len(x)) for n in IDS} for l in LANGS}
        paths = {l: None for l in LANGS}
        calls = []

        def execute(lang, row, pcm):
            self.assertNotIn((lang, row["id"]), calls)
            calls.append((lang, row["id"]))
            return ok_row(row, lang)

        def interrupted(lang, row, pcm):
            if len(calls) == 3:
                raise InterruptedError()
            return execute(lang, row, pcm)

        with tempfile.TemporaryDirectory(dir=HERE) as tmp, contextlib.redirect_stdout(io.StringIO()), \
             mock.patch.object(run, "PENDING", Path(tmp)/"pending"), \
             mock.patch.object(run, "FINAL", Path(tmp)/"final"), \
             mock.patch.object(run, "decode_wav", lambda raw, frames: x.copy()), \
             mock.patch.object(run, "members", lambda path, todo: ((k, b"wav") for k in todo)):
            with self.assertRaises(InterruptedError):
                run.collect(selected, plan, paths, KEYS, False, interrupted)
            self.assertFalse(run.FINAL.exists())
            self.assertEqual(len(calls), 3)
            with self.assertRaises(Invalid):
                run.collect(selected, plan, paths, {**KEYS, "manifest_sha256": EMPTY}, True, execute)
            done = run.collect(selected, plan, paths, KEYS, True, execute)
            self.assertEqual(len(calls), 20)
            self.assertTrue(done["complete"])
            self.assertFalse(run.PENDING.exists())
            self.assertEqual(run.collect(selected, plan, paths, KEYS, True, execute), done)

    def test_turn_synthesizes_only_exact_approved_messages(self):
        for code in LANGS:
            for outcome in ("PASS", "RETRY_NUMBER", "FAIL_CONTENT"):
                pcm = np.full(81920, 0.1, dtype="<f4")
                observer = run.Requests(code, digest(pcm.tobytes()), Sink())
                template = NS(_segments=lambda s: s.split(". "), pronounce=lambda s, *a: s)
                d = state(code)
                if outcome == "FAIL_CONTENT":
                    d.last.source = MARKER

                def reply(text):
                    self.assertEqual(text, MARKER)
                    d.trace = [dict(hidden=MARKER)]
                    return REFUSE[code] if outcome == "PASS" else MARKER

                d.respond, d.retry = reply, lambda n: NUMBER[code]
                route = "giga-vosk/conflict" if outcome == "RETRY_NUMBER" else "giga-vosk/agreement"

                def pipe(packet, *args):
                    if packet["op"] == "asr":
                        return dict(engine=route), b""
                    return dict(sr=22050), np.full(5000, 1000, dtype="<i2").tobytes()

                request = observer.observe(pipe)

                def transcribe(pcm, lang, cancel, engine):
                    meta, _ = request(dict(op="asr", lang=lang, engine=engine), cancel, pcm.tobytes())
                    retry = outcome == "RETRY_NUMBER"
                    return NS(text="" if retry else MARKER, uncertain_number=retry, lang=lang, **meta)

                def speak(text, rate, cancel, lang):
                    self.assertNotEqual(outcome, "FAIL_CONTENT")
                    for part in template._segments(text):
                        meta, data = request(dict(op="tts", lang=lang, text=part, rate=rate,
                                                 speaker=None), cancel)
                        y = np.frombuffer(data, "<i2").astype("<f4")/32768
                        observer.sink.capture(y, meta["sr"], part)

                voice = NS(transcribe=transcribe, speak=speak, dictionary={})
                row = run.turn(voice, template, d, pcm, code, PLAN[code][IDS[0]], observer)
                self.assertNotIn(MARKER.encode(), json_bytes(row))
                self.assertEqual(row["status"], outcome)
                self.assertEqual(row["tts_calls"] == 0, outcome == "FAIL_CONTENT")

    def test_driver_interface_and_cleanup(self):
        # Real Python prefilter, segmentation, pronunciation and PCM conversion.
        # Both native endpoints are doubles. No service or model can be started.
        sys.path.insert(1, str(run.ROOT))
        if HERE.parent.name == "build" and (HERE.parent / "candidate-028/speech.py").is_file():
            sys.path.insert(1, str(HERE.parent / "candidate-028"))
        import speech

        class DialogueDouble:
            def __init__(self, root, runtime):
                self.sandbox = tempfile.TemporaryDirectory(dir=HERE)
                self.process = NS(poll=lambda: 0)
                self.reader = NS(is_alive=lambda: False)

            def begin(self, mode, lang):
                return state(lang, respond=lambda text: REFUSE[lang])

            def close(self):
                self.sandbox.cleanup()

        def stub_request(self, packet, cancel, data, timeout):
            if self.proc is None:
                self.proc = self._spawn()
            if packet["op"] == "asr":
                return dict(engine="giga-vosk/agreement", lang=packet["lang"], text=MARKER), b""
            return dict(sr=22050), np.full(5000, 1100, dtype="<i2").tobytes()

        def shell_disabled(argv, **kwargs):
            self.assertEqual(argv, [run.ROOT / "Samgai", "--voice-worker"])
            self.assertEqual(kwargs["env"]["SAMGAI_AUDIT"], "1")
            return NS(poll=lambda: 0, wait=lambda **kw: 0, stdin=io.BytesIO(), stdout=io.BytesIO())

        pcm = np.random.default_rng(5).normal(size=96000).astype("<f4") * .1
        with mock.patch.object(speech._Process, "request", stub_request), \
             mock.patch.object(run.subprocess, "Popen", shell_disabled):
            for lang in LANGS:
                spec = dict(id=IDS[0], pcm_sha256=digest(pcm.tobytes()), wav_sha256=EMPTY)
                dictionary = json.loads((run.ROOT / "pronunciation.json").read_bytes())
                for name, text in (("PASS", REFUSE), ("RETRY_SPEECH", REPEAT),
                                   ("RETRY_NUMBER", NUMBER)):
                    spoken = speech.pronounce(text[lang], dictionary, lang)
                    self.assertEqual(len(list(speech._segments(spoken))), PARTS[name][lang])
                row = run.trial(NS(InstalledDialogue=DialogueDouble), speech, run.ROOT, {},
                                lang, spec, pcm)
                self.assertEqual(row["reset"], 1)
                self.assertEqual(row["status"], "PASS")
                self.assertEqual(row["tts_calls"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
