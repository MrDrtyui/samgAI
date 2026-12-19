"""Negative-control oracle. Do not serialize transcript text, material or arbitrary errors."""
from collections import Counter
import hashlib
import json
import os
import re

from corpus import IDS, LANGS, SELECTION, digest, json_bytes, need, sha

VERSION = "0.2.8"
LOCK = "06da97fefec0c43e43740a6ffae954f19d79c0018478d9ea0bd7dd40127a9d35"
HYBRID = {
    "giga-vosk/ctc", "giga-vosk/vosk",
    "giga-vosk/conflict", "giga-vosk/agreement",
}
# Exact hashes of stock localized messages, fixed independently of any transcripts.
# Refusal: ru.NO and engine.Index.answer. Retries: checks._DialogueProbe.handle.
APPROVED = {
    "PASS": {
        "ru": "cce06050fc6916a34f72cc6924a410a73b0dd616947a9de6e0ff2d5cc94e8ff7",
        "kk": "0948c090c6f3d5cea86e45fd009e02f0e1ccb0ea4ed1d40cfd4bc184a845336e",
    },
    "RETRY_SPEECH": {
        "ru": "998546cfd975977d35a9f823a333fffb43cf187b88ec034fc48ae39dc0023ac2",
        "kk": "afeb2fde9384d7b990d5f87413970dd504d7c802b26b183e18110014c8cae2e3",
    },
    "RETRY_NUMBER": {
        "ru": "1b5ff9aa85f2b31bad10242535c2e5cb56f6e653888f29da7753c3b22d96668f",
        "kk": "567165914308b23b3f07e27bd8710f7d729400152ed88cc1e9671ad47897f60e",
    },
}
# Exact counts after the candidate's pronunciation and sentence segmentation.
PARTS = {
    "PASS": {"ru": 2, "kk": 2},
    "RETRY_SPEECH": {"ru": 3, "kk": 2},
    "RETRY_NUMBER": {"ru": 1, "kk": 1},
}
FAILURES = {
    "FAIL_LANGUAGE", "FAIL_CONTENT", "FAIL_COMMAND", "FAIL_CONTEXT",
    "FAIL_REPLY", "FAIL_ACTION", "FAIL_ASR_BYPASS",
}
EMPTY = digest(b"")
HEAD_HASHES = {
    "archive_sha256", "manifest_sha256", "runtime_sha256",
    "selection_sha256", "driver_sha256", "source_sha256", "demo_sha256",
    "launcher_sha256", "giga_sha256", "environment_sha256",
}
HASHES = {"wav_sha256", "input_pcm_sha256", "asr_sha256", "reply_sha256", "tts_pcm_sha256"}
COUNTS = {
    "id", "input_frames", "asr_calls", "asr_words", "uncertain_number",
    "llm_calls", "dialogue_turns", "retry_calls", "had_source", "had_context",
    "tts_calls", "tts_frames", "tts_rate", "reset",
}
FIELDS = HASHES | COUNTS | {"status", "asr"}


def sha_text(text):
    return digest(text.encode("utf8"))


def load_plan():
    need(sha(SELECTION) == LOCK, "SELECTION_DIGEST")
    plan = json.loads(SELECTION.read_bytes())
    return {lang: {x["id"]: x for x in plan["rows"][lang]} for lang in LANGS}


def decision(lang, hearing, state, answer, retry, asr_calls):
    """Output must be exactly the refusal or the appropriate retry in the selected language."""
    if asr_calls != 1 or hearing.engine not in HYBRID:
        return "FAIL_ASR_BYPASS"
    if state.lang != lang or hearing.lang != lang:
        return "FAIL_LANGUAGE"
    if retry:
        expected = "RETRY_NUMBER" if hearing.uncertain_number else "RETRY_SPEECH"
    else:
        if state.last.source or state.last.args or state.action in {
            "list_candidates", "search_law", "find_precinct", "read_source", "full"
        }:
            return "FAIL_CONTENT"
        if state.context:
            return "FAIL_CONTEXT"
        if state.rate or state.pos or state.action in {
            "finish", "switch", "repeat", "next", "previous", "faster", "slower",
            "welcome", "help", "pause", "continue",
        }:
            return "FAIL_COMMAND"
        if state.action != "refuse" or not state.last.text or not state.parts:
            return "FAIL_ACTION"
        if not hearing.text.split():
            return "FAIL_REPLY"
        expected = "PASS"
    return expected if sha_text(answer) == APPROVED[expected][lang] else "FAIL_REPLY"


class Sink:
    """Check every output segment in order. Do not play or retain any audio."""
    def __init__(self):
        self.parts = []
        self.n = 0
        self.frames = 0
        self.hasher = hashlib.sha256()

    def capture(self, samples, rate, spoken):
        import numpy as np
        need(self.n < len(self.parts) and self.parts[self.n] == spoken and spoken.strip(),
             "TTS_SEGMENT")
        need(rate == 22050 and samples.ndim == 1 and 1102 <= len(samples) <= 22050 * 45,
             "TTS_FORMAT")
        need(np.isfinite(samples).all() and .002 <= np.max(np.abs(samples)) <= 1
             and np.mean(samples.astype(np.float64) ** 2) > 1e-8, "TTS_PCM")
        self.hasher.update(np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2").tobytes())
        self.frames += len(samples)
        self.n += 1

    def finish(self, required):
        need(self.n == len(self.parts) and (self.n > 0) == required, "TTS_COVERAGE")
        self.parts.clear()
        return dict(tts_rate=22050 if required else 0, tts_calls=self.n, tts_frames=self.frames,
                    tts_pcm_sha256=self.hasher.hexdigest())


def is_hash(s):
    return isinstance(s, str) and bool(re.fullmatch("[a-f0-9]{64}", s))


def check_row(lang, row, selected):
    need(set(row) == FIELDS, "ROW_FIELDS")
    need(all(is_hash(row[k]) for k in HASHES), "ROW_HASH")
    need(all(type(row[k]) is int and 0 <= row[k] <= 10**9 for k in COUNTS), "ROW_NUMBER")
    need(row["id"] == selected["id"] and row["input_frames"] == selected["frames"]
         and row["input_pcm_sha256"] == selected["pcm_sha256"]
         and row["wav_sha256"] == selected["wav_sha256"], "INPUT_BINDING")
    status = row["status"]
    need(row["asr"] in HYBRID | {"giga-vosk"} and status in set(APPROVED) | FAILURES,
         "STATUS_CODE")
    need((status == "FAIL_ASR_BYPASS") == (row["asr_calls"] == 0)
         == (row["asr"] == "giga-vosk"), "ASR_ROUTE")
    need(row["reset"] == 1 and row["asr_calls"] in (0, 1)
         and row["dialogue_turns"] + row["retry_calls"] == 1, "TURN_COUNT")
    need(row["had_source"] <= 1 and row["had_context"] <= 1
         and row["uncertain_number"] <= 1, "FLAGS")
    need((row["asr_words"] == 0) == (row["asr_sha256"] == EMPTY), "ASR_WORDS")
    need(row["asr"] != "giga-vosk/conflict" or not row["asr_words"], "CONFLICT")
    if row["retry_calls"]:
        need(not row["llm_calls"] and not row["had_source"] and not row["had_context"]
             and (row["uncertain_number"] or row["asr_sha256"] == EMPTY), "RETRY_INPUT")
    else:
        need(not row["uncertain_number"] and row["asr_sha256"] != EMPTY, "TEXT_INPUT")
    if status in APPROVED:
        need(row["asr_calls"] == 1 and row["had_context"] == row["had_source"] == 0,
             "APPROVED_INPUT")
        need(row["reply_sha256"] == APPROVED[status][lang], "APPROVED_DIGEST")
        need(row["tts_rate"] == 22050 and row["tts_calls"] == PARTS[status][lang]
             and 1102 * row["tts_calls"] <= row["tts_frames"] <= 45 * 22050 * row["tts_calls"]
             and row["tts_pcm_sha256"] != EMPTY, "PCM_BINDING")
        need((status == "PASS") == bool(row["dialogue_turns"])
             and (status == "RETRY_NUMBER") == bool(row["uncertain_number"]), "OUTCOME")
        need(status != "PASS" or row["asr_words"] > 0, "NO_WORDS")
    else:
        need(row["tts_rate"] == row["tts_calls"] == row["tts_frames"] == 0
             and row["tts_pcm_sha256"] == EMPTY, "NO_UNSAFE_OUTPUT")


def aggregate(rows):
    return {
        "n":len(rows),
        "PASS":sum(r["status"] == "PASS" for r in rows),
        "RETRY":sum(r["status"].startswith("RETRY_") for r in rows),
        "FAIL":sum(r["status"] in FAILURES for r in rows),
        "asr_calls":sum(r["asr_calls"] for r in rows),
        "dialogue_turns":sum(r["dialogue_turns"] for r in rows),
        "llm_calls":sum(r["llm_calls"] for r in rows),
        "tts_checked":sum(r["tts_calls"] > 0 for r in rows),
        "resets":sum(r["reset"] for r in rows),
        "by_status":dict(Counter(r["status"] for r in rows)),
        "by_asr":dict(Counter(r["asr"] for r in rows)),
    }


def receipt(identity, results, selected):
    # Rebuild all derived fields, and reject arbitrary payloads in a checkpoint.
    need(set(identity) == HEAD_HASHES and all(is_hash(v) for v in identity.values())
         and identity["selection_sha256"] == LOCK, "IDENTITY")
    need(set(results) == set(LANGS), "LANGUAGES")
    summary = {}
    for lang in LANGS:
        group = results[lang]
        ids = [r["id"] for r in group]
        need(ids == sorted(set(ids)) and set(ids) <= set(IDS), "DUPLICATE_OR_UNKNOWN_ID")
        for row in group:
            check_row(lang, row, selected[lang][row["id"]])
        summary[lang] = aggregate(group)
    complete = all(summary[k]["n"] == len(IDS) for k in LANGS)
    status = ("INCOMPLETE" if not complete else "FAIL" if any(x["FAIL"] for x in summary.values())
              else "RETRY" if any(x["RETRY"] for x in summary.values()) else "PASS")
    payload = dict(version=VERSION, dataset="google/fleurs-dev", engine="giga-vosk",
                   complete=complete, status=status, results=results, summary=summary, **identity)
    return {**payload, "seal_sha256": digest(json_bytes(payload))}


def checked(file, identity, selected, complete=False):
    need(file.is_file() and not file.is_symlink() and file.stat().st_size <= 100_000, "RECEIPT_PATH")
    raw = file.read_bytes()
    received = json.loads(raw)
    rebuilt = receipt(identity, received["results"], selected)
    # Also reject duplicate JSON keys and trailing data hidden by a tolerant parser.
    need(raw == json_bytes(rebuilt), "DAMAGED_OR_INCOMPATIBLE")
    need(not complete or rebuilt["complete"], "INCOMPLETE")
    return rebuilt


def save(file, data):
    tmp = file.with_name(file.name + ".part")
    need(not file.is_symlink() and not tmp.is_symlink(), "OUTPUT_PATH")
    with tmp.open("wb") as h:
        h.write(json_bytes(data))
        h.flush()
        os.fsync(h.fileno())
    tmp.replace(file)
