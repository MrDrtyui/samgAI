"""Local tests for scripts/native_entities.py. No models or application startup."""
import io
import sys
from contextlib import redirect_stdout
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

TREE = Path(__file__).resolve().parents[1]
ROOT = TREE if (TREE / "acceptance.py").is_file() else Path.cwd().resolve()
SPEC = importlib.util.spec_from_file_location("native_entities", TREE / "scripts/native_entities.py")
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class NativeEntities(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = audit.load_rules(ROOT)
        cls.cases = cls.rules.a.load_cases()[1]

    def assess(self, answer, transcript, fact="кандидат", lang="ru"):
        step = dict(facts=[fact] if fact else [], forbid=[])
        return audit.assess(self.rules, answer, transcript, step, lang, [])

    def test_numbers_and_names_for_every_kind_of_answer(self):
        self.assertEqual(self.assess("Кандидат Сказочная.", "Кандидат Морская.")["errors"], ["surname"])
        self.assertEqual(self.assess("Оқу 1.2.2", "Оқу 1.2.3", "оқу", "kk")["errors"], ["number"])
        self.assertEqual(self.assess("Он кандидат.", "Он кандидат.")["status"], "PASS")
        self.assertEqual(self.assess("Он кандидат.", "Кандидат 10.")["errors"], ["unexpected_number"])
        self.assertEqual(self.assess("Кандидат.", "Кандидат Морская.")["errors"], ["unexpected_surname"])
        self.assertEqual(self.assess("Бап он", "Бап 10", "бап", "kk")["status"], "PASS")
        self.assertEqual(self.assess("Выберите город", "Выберите", None)["status"], "BLOCKED")

    def test_sealed_synthetic_history(self):
        # Historical tiny results are provenance-bound test inputs only. Do not
        # call them inline Small, run inference, or write a new acceptance score.
        archive = ROOT / "evidence/baseline-027"
        if not (archive / "reverse-final.json").exists():
            self.skipTest("historical fixture not present in this checkout")
        original, sha = audit.read(archive / "final.json")
        reverse, _ = audit.read(archive / "reverse-final.json")
        self.assertEqual(reverse["protocol_sha256"], sha)
        inputs, hashes, manifest = audit.input_manifest(self.rules, original, archive)
        self.assertEqual(manifest, sha)
        self.assertEqual(len(hashes), 268)
        checked = 0
        for lang in ("ru", "kk"):
            for case, raw in zip(self.cases, original["results"][lang], strict=True):
                self.assertEqual(case["id"], raw["id"])
                if case["layer"] != "speech":
                    continue
                for n, (step, row) in enumerate(zip(case[lang], raw["steps"], strict=True), 1):
                    key = f"{case['id']}-{n}"
                    rel = f"{lang}/{key}.wav"
                    back = reverse["results"][lang][key]
                    self.assertEqual(hashes[rel], audit.sha(inputs / rel))
                    self.assertEqual(back["sha256"], row["output_sha256"])
                    self.assertEqual(back["sha256"], audit.sha(archive / "final.audio" / rel))
                    voice = row["lang"] if len(set(row["tts"])) == 1 else None
                    result = audit.assess(self.rules, row["answer"], back["reverse_text"], step, voice, [])
                    if key == "S011-1" and lang == "ru":
                        self.assertEqual(row["action"], "search_law")
                        self.assertEqual(row["errors"], [])
                        self.assertEqual(result["errors"], ["number"])
                        self.assertEqual(result["status"], "FAIL")
                    checked += 1
        self.assertEqual(checked, 268)
        self.assertEqual(audit.sha(archive / "final.json"), sha)

    def test_bound_files_and_series(self):
        # Minimal metadata fixture. The bytes test hash binding, not audio quality.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        inputs, outputs = tmp / "in", tmp / "out"
        case = {"layer": "speech", "id": "T1"}
        data = {"results": {}}
        hashes = {}
        for lang in ("ru", "kk"):
            text = {"ru": "Кандидат Сказочная.", "kk": "Бап он."}[lang]
            step = dict(voice=lang, input="X", actions=["test"], sources=[], facts=[], forbid=[])
            case[lang] = [step]
            rel = f"{lang}/T1-1.wav"
            for folder in (inputs, outputs):
                (folder / lang).mkdir(parents=True)
                (folder / rel).write_bytes((folder.name + lang).encode())
            hashes[rel] = audit.sha(inputs / rel)
            row = dict(input="X", expected=["test"], sources=[], input_sha256=hashes[rel],
                       output_sha256=audit.sha(outputs / rel), answer=text, errors=[],
                       reverse_engine=[audit.SMALL], reverse_text=text, independent_asr=True,
                       asr="giga-vosk/agreement", tts=[self.rules.speech.VOICES[lang]])
            data["results"][lang] = [dict(id="T1", status="PASS", dialogue="installed", steps=[row])]

        data["summary"] = {k: self.rules.a.stats(v) for k, v in data["results"].items()}

        def check():
            return audit.check_cases(self.rules, [case], data, inputs, outputs, hashes)

        self.assertEqual(check()["status"], "PASS")
        ru = data["results"]["ru"][0]["steps"][0]
        with patch.dict(ru, reverse_text="Кандидат Морская."):
            self.assertEqual(check()["status"], "FAIL")
        for changes in (dict(reverse_engine=["vosk"]), dict(input="Y"),
                        dict(input_sha256="0" * 64), dict(output_sha256="0" * 64),
                        dict(independent_asr=False), dict(reverse_skipped=True)):
            with patch.dict(ru, changes), self.assertRaises(ValueError):
                check()
        with patch.dict(data["results"], kk=[]), self.assertRaises(ValueError):
            check()
        with patch.dict(hashes, {"kk/T1-1.wav": "0" * 64}), self.assertRaises(ValueError):
            check()
        (outputs / "ru/T1-1.wav").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            check()

    def test_headers_and_cli_binding(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        p = tmp / "run.json"
        p.write_bytes(b'{"level":"wav","level":"text"}')
        self.assertEqual(audit.audit(p, ROOT, tmp)["status"], "BLOCKED")
        p.write_bytes(b"{}")
        result = audit.audit(p, ROOT, tmp, expected_sha="0" * 64)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("SHA mismatch", result["reason"])
        headers = dict(level="wav", origin="synthetic", generated=False, llm=True,
                       asr="giga-vosk", partial=False, quick=False, lang=None, only=None)
        for change in (dict(origin="human"), dict(quick=True), dict(generated=True),
                       dict(partial=True), dict(only="S011"), dict(lang="ru")):
            with self.assertRaisesRegex(ValueError, "complete native"):
                audit.identity(self.rules, {**headers, **change}, ROOT, tmp)

    def test_cli_checks_binding_and_keeps_input_immutable(self):
        # Isolated negative-fixture run. No installation, real ASR or scoring.
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = tmp / "Тест проверки.app"
        assets = app / "Contents/Resources"
        (assets / "models").mkdir(parents=True)
        for name in ("Samgai", "demo.sqlite", "models/manifest.json"):
            (assets / name).write_bytes(b"unit test placeholder")
        runtime = self.rules.a.installed_runtime(assets, "installed")
        names = ("acceptance.py", "engine.py", "session.py", "materials.py", "ru.py",
                 "speech.py", "voice_models.py")
        files = {name: audit.sha(ROOT / name) for name in names}
        files.update({"installed/" + k: v for k, v in runtime["files"].items()})
        files["installed/demo.sqlite"] = files.pop("installed/demo")
        data = dict(level="wav", origin="synthetic", generated=False, llm=True, files=files,
                    asr="giga-vosk", partial=False, quick=False, lang=None, only=None,
                    independent=False, dialogue_runtime=runtime, results={}, summary={},
                    sha256=self.rules.a.HASHES["acceptance-v1"])
        inputs = tmp / "final-in"
        outputs = tmp / "example.audio"
        for lang in audit.LANGS:
            rows = data["results"][lang] = []
            (inputs / lang).mkdir(parents=True)
            (outputs / lang).mkdir(parents=True)
            for case in self.cases:
                record = dict(id=case["id"], steps=[], status="NOT_RUN")
                rows.append(record)
                if case["layer"] != "speech":
                    continue
                record.update(dialogue="installed", status="FAIL")
                for i, step in enumerate(case[lang], 1):
                    rel = f"{lang}/{case['id']}-{i}.wav"
                    (inputs / rel).write_bytes(b"unit test input")
                    (outputs / rel).write_bytes(b"unit test output")
                    record["steps"].append(dict(input=step["input"], expected=step["actions"],
                        sources=step["sources"], answer="123", reverse_text="124",
                        errors=["reverse_transcription"], input_sha256=audit.sha(inputs / rel),
                        output_sha256=audit.sha(outputs / rel), tts=[self.rules.speech.VOICES[step["voice"]]],
                        asr="giga-vosk/ctc", independent_asr=True, reverse_engine=[audit.SMALL]))
            data["summary"][lang] = self.rules.a.stats(rows)
        (inputs / ".samgai-synthetic").write_text(data["sha256"], "ascii")
        (tmp / "final.json").write_text(json.dumps(dict(data, generated=True)), "utf8")
        protocol = tmp / "example.json"
        protocol.write_text(json.dumps(data), "utf8")
        digest = audit.sha(protocol)
        # Point the input catalog at the temporary fixture instead of source/evidence.
        manifest = audit.input_manifest
        args = ["native_entities.py", "--installed", str(app), "--expected-sha256", digest,
                "--output-dir", str(tmp / "proof"), str(protocol)]
        with patch.object(audit, "ROOT", ROOT), patch.object(audit, "input_manifest",
                lambda rules, protocol, folder: manifest(rules, protocol, tmp)), \
                patch.object(sys, "argv", args), redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main(), 1)
        proof = json.loads((tmp / "proof/example.entities.json").read_bytes())
        self.assertEqual(proof["protocol_sha256"], digest)
        self.assertEqual(proof["status"], "FAIL")
        for lang in audit.LANGS:
            self.assertEqual(proof["summary"][lang]["FAIL"], 134)
            for row in proof["results"][lang].values():
                self.assertIn("number", row["errors"])
        self.assertEqual(audit.sha(protocol), digest)

    def test_windows_loads_exact_proof_and_never_promotes_failure(self):
        ps = (TREE / "scripts/test-installed.ps1").read_text("ascii")
        driver = ps.split("$driver = @'\n", 1)[1].split("\n'@", 1)[0]
        ns = {"__name__": "isolated_native_driver"}
        exec(compile(driver, "test-installed.ps1", "exec"), ns)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        report = folder / "Wav.json"
        report.write_bytes(b"{}")
        proof = folder / "Wav.entities.json"
        valid = dict(protocol_sha256=audit.sha(report), scope="synthetic-inline-reverse",
                     input_set_sha256="a" * 64,
                     reverse_engine=audit.SMALL, status="PASS", platform="windows-embedded",
                     checker_sha256=audit.sha(TREE / "scripts/native_entities.py"),
                     rules_sha256=audit.sha(ROOT / "tests/acceptance_reverse.py"),
                     results={lang: {str(i): {} for i in range(134)} for lang in audit.LANGS},
                     summary={lang: {"PASS": 134} for lang in audit.LANGS})

        def trial(raw="PASS", code=0, **change):
            proof.write_text(json.dumps({**valid, **change}), "utf8")
            ns["run"] = Mock(return_value={"exit":code, "audit_denials":0})
            # Simulate the layout after copying staged scripts into the checkout.
            ns["digest"] = lambda path: audit.sha(TREE / "scripts/native_entities.py"
                if path.name == "native_entities.py" else path)
            result = {"status": raw, "sha256": audit.sha(report), "input_set_sha256":"a" * 64}
            ns["check_inline"](folder, ROOT, report, folder, result)
            self.assertEqual(result["inline_status"], raw)
            args = ns["run"].call_args.args[0]
            self.assertEqual(args[args.index("--expected-sha256") + 1], audit.sha(report))
            self.assertEqual(args[-1], report)
            return result["status"]

        self.assertEqual(trial(), "PASS")
        self.assertEqual(trial(raw="FAIL"), "FAIL")
        self.assertEqual(trial(code=1, status="FAIL"), "FAIL")
        self.assertEqual(trial(protocol_sha256="0" * 64), "BLOCKED")
        self.assertEqual(trial(checker_sha256="0" * 64), "BLOCKED")
        self.assertEqual(trial(input_set_sha256="0" * 64), "BLOCKED")
        self.assertEqual(trial(summary={lang: {"PASS":133} for lang in audit.LANGS}), "BLOCKED")
        self.assertEqual(trial(code=1), "BLOCKED")


if __name__ == "__main__":
    unittest.main()
