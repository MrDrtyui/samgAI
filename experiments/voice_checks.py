"""KK Vosk comparison on shipped diagnostic WAV, controls and confusers. No Qwen or TTS."""

import ctypes
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import acceptance as a
from checks import SPOKEN
from engine import Encoder
from scripts.voice_grammar import command
from session import Dialogue
from speech import load_wav, check_audio
from voice_worker import LocalModels
from voice_kk import LARGE, sha, recognition


def run():
    def deny(event, args):
        if event in (
            "socket.connect",
            "socket.sendto",
            "socket.getaddrinfo",
            "subprocess.Popen",
            "os.system",
        ):
            raise PermissionError(event)

    sys.addaudithook(deny)
    evidence = ROOT / "evidence"
    samples = evidence / "kk-voice-check-inputs"
    report_path = evidence / "kk-voice-checks.json"
    spoken = json.loads((samples / "protocol.json").read_bytes())
    station = json.loads((samples / "S091.json").read_bytes())
    commands = json.loads((evidence / "grammar/application.json").read_bytes())[
        "results"
    ]["kk"]
    locked = json.loads((evidence / "grammar/results.json").read_bytes())["results"][
        "kk"
    ]
    enc = Encoder(ROOT / "models/semantic")
    snapshots = {}
    report = dict(
        physical_audio=False, qwen=False, tts=False, origin="synthetic", results={}
    )
    for mode, assets in [("large", LARGE), ("small", ROOT / "models/vosk-kk")]:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            models = root / "models"
            models.mkdir()
            for asset in ("runner", "vosk-ru"):
                (models / asset).symlink_to(
                    ROOT / "models" / asset, target_is_directory=True
                )
            (models / "vosk-kk").symlink_to(assets, target_is_directory=True)
            model = LocalModels(root)

            def read(wav):
                check_audio(wav)
                return recognition(model, load_wav(wav), "kk")

            ix = a.fixture("demo", root, enc, snapshots)
            d = Dialogue(ix, True, None)
            d.lang = "kk"
            main = []
            controls = []
            outputs = []
            report["results"][mode] = dict(
                model_sha256=sha(assets / "am/final.mdl"),
                mandatory=main,
                controls=controls,
                auxiliary=outputs,
            )
            for i, (question, fact, source) in enumerate(SPOKEN["kk"]):
                wav = ROOT / "demo/audio/kk" / f"input-{i + 5:02d}.wav"
                item = spoken[i]
                assert sha(wav) == sha(samples / item["input"]) == item["sha256"][0]
                hit = read(wav)
                answer = d.respond(hit["text"]) if hit["text"] else ""
                ok = bool(
                    answer
                    and fact in answer
                    and source in d.last.source
                    and d.lang == "kk"
                    and d.action == item["action"]
                )
                main.append(
                    dict(
                        case=wav.name,
                        question=question,
                        sha256=sha(wav),
                        hit=hit,
                        answer=answer,
                        source=d.last.source,
                        action=d.action,
                        passed=ok,
                        same_answer=answer == item["answer"],
                    )
                )
            d = Dialogue(ix, True, None)
            d.lang = "kk"
            wav = samples / "S091-input.wav"
            hit = read(wav)
            answer = d.respond(hit["text"]) if hit["text"] else ""
            ok = bool(
                "жазба 3" in d.last.source
                and "Кораблей" in answer
                and "5" in answer
                and d.action == "find_precinct"
            )
            main.append(
                dict(
                    case="S091",
                    question=station["query"],
                    sha256=sha(wav),
                    hit=hit,
                    answer=answer,
                    source=d.last.source,
                    action=d.action,
                    passed=ok,
                    same_answer=answer == station["answer"],
                )
            )
            print(
                mode,
                "mandatory",
                [
                    (m["case"], m["hit"]["text"], m["passed"], m["same_answer"])
                    for m in main
                ],
                flush=True,
            )
            for row, original in zip(commands, locked, strict=True):
                wav = evidence / row["wav"]
                assert (
                    sha(wav) == original["sha256"]
                    and row["expected"] == original["expected"]
                )
                hit = read(wav)
                action = command(hit["text"])
                controls.append(
                    dict(
                        wav=row["wav"],
                        sha256=sha(wav),
                        question=row["prompt"],
                        hit=hit,
                        action=action,
                        expected=row["expected"],
                        passed=action == row["expected"],
                        original_passed=row["passed"],
                    )
                )
            for pos in (True, False):
                group = [r for r in controls if bool(r["expected"]) == pos]
                print(
                    mode,
                    pos,
                    sum(r["passed"] for r in group),
                    len(group),
                    [
                        (r["question"], r["hit"]["text"], r["action"])
                        for r in group
                        if not r["passed"]
                    ],
                    flush=True,
                )
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), "utf8"
            )
            # Supplementary re-transcription of already shipped answers, separate from the input tests.
            for output, expected in [
                (samples / "S091-output.wav", station["answer"]),
                *[(samples / row["output"], row["answer"]) for row in spoken],
            ]:
                hit = read(output)
                outputs.append(
                    dict(
                        wav=output.name,
                        sha256=sha(output),
                        hit=hit,
                        expected=expected,
                        expected_numbers=a.entities(expected)["number"],
                        detected_numbers=a.entities(hit["text"])["number"],
                    )
                )
            free = model.vosk.lib.vosk_model_free
            free.argtypes = [ctypes.c_void_p]
            free.restype = None
            for ptr in model.vosk.models.values():
                free(ptr)
            model.vosk.models.clear()
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), "utf8"
            )


if __name__ == "__main__":
    run()
