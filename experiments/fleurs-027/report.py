"""Verify all paired measurements before publishing aggregate metrics."""
import argparse
from collections import Counter
import math
from pathlib import Path
from statistics import median

from score import (
    APP, BASELINE, BASELINE_SHA, ENGINE, HERE, LANGS, ROOT, STATE, VERSION,
    check, exclusive, historical, identity, installed, metadata_only, read,
    sha, totals, validate, write,
)


def summary(rows, version, scope, trial_sha, tar_sha):
    # Keep the same timing definition as the old scorer, including its treatment of resume.
    warm = sorted(row["asr_s"] for row in rows[1:])
    counts = totals(rows)
    check(len(rows) == 48 and counts["digits"] == 18, "incomplete measurements")
    result = dict(
        **counts, n=len(rows), wer=counts["edits"] / counts["words"],
        audio_s=counts["frames"] / 16000, first_s=rows[0]["asr_s"], warm_n=len(warm),
        median_s=median(warm), p95_s=warm[math.ceil(.95 * len(warm)) - 1],
        rtf=sum(r["asr_s"] for r in rows) * 16000 / counts["frames"],
        archive_audio_sha256=tar_sha, metrics_sha256=trial_sha, version=version, scope=scope,
    )
    if version == VERSION:
        result["routes"] = dict(Counter(route for row in rows for route in row["routes"]))
        check(sum(result["routes"].values()) == len(rows) + result["splits"], "chunk coverage")
    return result


def differences(now, prior):
    changes = Counter()
    for new, old in zip(now, prior, strict=True):
        check(all(new[k] == old[k] for k in ("id", "sha256", "frames", "words", "digits", "splits")), "pair")
        edits = new["edits"] - old["edits"]
        changes["better" if edits < 0 else "worse" if edits > 0 else "equal"] += 1
        if old["digits"]:
            delta = new["digit_match"] - old["digit_match"]
            changes["digits_recovered" if delta > 0 else "digits_lost" if delta < 0 else "digits_unchanged"] += 1
    return {name: changes[name] for name in (
        "better", "worse", "equal", "digits_recovered", "digits_lost", "digits_unchanged"
    )}


def report(root):
    corpora = metadata_only()
    app = installed(root)
    results, paired, records = {}, {}, {}
    for lang, (tar_sha, entries) in corpora.items():
        path = STATE / lang / (ENGINE + ".json")
        doc = read(path)
        current = validate(doc, identity(app, lang), entries)
        results[lang] = {ENGINE: summary(current, VERSION, "installed", sha(path), tar_sha)}
        records[lang] = doc
        paired[lang] = {}
        for decoder in ("vosk", "vosk-large") if lang == "kk" else ("vosk",):
            previous = historical(lang, decoder, entries)
            mode = "historical installed" if decoder == "vosk" else "historical external"
            trial = BASELINE["trials"][f"{lang}/{decoder}.json"]
            results[lang][decoder] = summary(previous, BASELINE["version"], mode, trial, tar_sha)
            paired[lang][decoder] = differences(current, previous)
    output = dict(
        dataset="google/fleurs", split="dev", origin="human_read_speech", purpose="ASR only",
        authors="Conneau et al., 2022", license="CC-BY-4.0",
        url="https://huggingface.co/datasets/google/fleurs",
        version=VERSION, selection=BASELINE["selection"],
        labels={lang: doc["binding"]["labels"] for lang, doc in records.items()},
        archive_sha256=app["archive_sha256"], runtime_sha256=app["worker"],
        manifest_sha256=app["models"], giga_revision=app["giga_revision"], assets=app["assets"],
        installed=[ENGINE], baseline_sha256=BASELINE_SHA, historical=BASELINE,
        results=results, paired_against_historical=paired,
    )
    for lang in LANGS:
        # Publish only fully validated per-record counters, never transcripts or PCM.
        dst = HERE / lang / (ENGINE + ".json")
        write(dst, records[lang])
        check(sha(dst) == results[lang][ENGINE]["metrics_sha256"], "changed published metrics")
        for decoder, row in results[lang].items():
            print(lang, decoder, row["version"], "WER", round(100 * row["wer"], 2),
                  "digits", row["digit_match"], "out of", row["digits"])
    write(ROOT / "evidence/fleurs-027.json", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=APP)
    args = parser.parse_args()
    with exclusive():
        report(args.root.resolve())
