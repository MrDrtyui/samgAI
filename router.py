"""Local action generation. No shell, network, document text or unbounded output."""

import atexit
import json
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

TOOLS = dict(
    A="search_law",
    B="find_precinct",
    C="list_candidates",
    D="read_source",
    E="select",
    F="neutral",
    G="refuse",
    H="full",
    I="repeat",
)
SYSTEM = """Классифицируй реплику на русском или казахском. Верни JSON с одной буквой action.
A — вопрос по документам, закону, услугам, предметам
B — адрес участка, учаске, уточнение города
C — кто участвует в выборах, кандидаты, үміткерлер
D — откуда информация
E — выбор пункта из списка
F — совет за кого голосовать
G — постороннее
H — читать целиком
I — повторить"""
PREFIX = "<|im_start|>system\n" + SYSTEM + "<|im_end|>\n<|im_start|>user\n"
SUFFIX = (
    ' /no_think<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n{"action":"'
)


@dataclass(frozen=True)
class Action:
    name: str
    confidence: float
    question: str
    lang: str


class Router:
    def __init__(self, root, timeout=30):
        self.root = Path(root).resolve()
        self.timeout = timeout
        self.worker = None
        self.calls = 0
        self.lock = threading.RLock()
        atexit.register(self.close)

    def close(self):
        with self.lock:
            p = self.worker
            self.worker = None
            if p is not None:
                if p.poll() is None:
                    p.kill()
                p.wait()
                p.stdin.close()
                p.stdout.close()

    def send(self, msg):
        b = msg.encode()
        self.worker.stdin.write(str(len(b)).encode() + b"\n" + b)
        self.worker.stdin.flush()

    def start(self):
        wd = self.root / "runner"
        exe = wd / ("route.exe" if os.name == "nt" else "route")
        self.worker = p = subprocess.Popen(
            [str(exe), "../llm/qwen3-4b.gguf", "".join(TOOLS)],
            cwd=wd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.answers = answers = queue.Queue()

        def receive():
            try:
                for line in p.stdout:
                    answers.put(line)
            finally:
                answers.put(None)

        threading.Thread(target=receive, daemon=True).start()
        self.send(PREFIX)

    def route(self, q, lang, topic="", cancel=None):
        if lang not in ("ru", "kk") or not 0 < len(q) <= 400 or "<|" in q:
            raise ValueError("Invalid input")
        with self.lock:
            try:
                end = time.monotonic() + self.timeout
                if self.worker is None:
                    self.start()
                self.send(
                    json.dumps(
                        dict(
                            previous="участок " + topic[5:] + ", уточните город"
                            if topic.startswith("city:")
                            else topic,
                            question=q,
                        ),
                        ensure_ascii=False,
                    )
                    + SUFFIX
                )
                while time.monotonic() < end:
                    if cancel and cancel.is_set():
                        raise InterruptedError()
                    try:
                        raw = self.answers.get(timeout=0.04)
                    except queue.Empty:
                        continue
                    if not raw:
                        raise RuntimeError("llama.cpp")
                    letter, prob = raw.decode("ascii").split()
                    if not 0 <= float(prob) <= 1:
                        raise ValueError("logits")
                    self.calls += 1
                    return Action(TOOLS[letter], float(prob), q, lang)
                raise TimeoutError("llama.cpp")
            except Exception:
                self.close()
                raise


def config():
    return dict(
        prefix=PREFIX,
        suffix=SUFFIX,
        tools=TOOLS,
        max_tokens=1,
        decoding="greedy constrained",
        n_ctx=1024,
        threads=4,
    )


if __name__ == "__main__":
    import sys

    r = Router(
        Path(__file__).resolve().parent
        if (Path(__file__).resolve().parent / "runner").exists()
        else Path("models")
    )
    errors = 0
    for lang, q, t, expected in [
        ("ru", "Как добраться до участка номер сто двадцать три?", "", "find_precinct"),
        ("ru", "А в Лазурске?", "city:123", "find_precinct"),
        (
            "ru",
            "Кто зарегистрирован кандидатом от нашего округа?",
            "",
            "list_candidates",
        ),
        (
            "kk",
            "Жүз жиырма үшінші сайлау учаскесінің мекенжайы қандай?",
            "",
            "find_precinct",
        ),
        ("kk", "Янтарск қаласында ше?", "city:123", "find_precinct"),
        ("kk", "Округімізде кімдер кандидат болып тіркелді?", "", "list_candidates"),
    ]:
        start = time.monotonic()
        a = r.route(q, lang, t)
        print(
            lang,
            q,
            a.name,
            a.confidence,
            round(time.monotonic() - start, 3),
            flush=True,
        )
        if a.name != expected:
            errors += 1
    sys.exit(bool(errors))
