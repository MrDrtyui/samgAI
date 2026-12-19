import os
import sys


def no_network(event, args):
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "socket.sendto",
        "socket.bind",
    }:
        if os.environ.get("SAMGAI_AUDIT") == "1":
            print("NETWORK BLOCKED", event, file=sys.stderr, flush=True)
        raise PermissionError("offline")


if __name__ == "__main__":
    sys.addaudithook(no_network)

os.environ.update(
    HF_HUB_OFFLINE="1",
    TRANSFORMERS_OFFLINE="1",
    HF_HUB_DISABLE_TELEMETRY="1",
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--disable-background-networking --disable-sync --disable-features=Translate --disable-breakpad",
)
import copy
import getpass
import hashlib
import json
import queue
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

from engine import Encoder, Index
from materials import Store, active, campaign_issue, demo, read, validate
from models import verify
from router import Router
from materials import pair_report, check_work, import_bundle, export_bundle
from training import Guide
from session import Controller, Dialogue, READY
from speech import WIN, Voice

ROOT = (
    Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
)
HOME = Path(os.getenv("SAMGAI_HOME", Path.home() / "Samgai"))
DEMO = "--work" not in sys.argv or "--demo" in sys.argv
MODE = "demo" if DEMO else "work"


def normalize_end(q):
    from session import COMMANDS, normalize
    import re

    return re.fullmatch(COMMANDS["finish"], normalize(q))


def password(p, salt):
    return hashlib.pbkdf2_hmac("sha256", p.encode(), salt, 600000)


def init():
    p = getpass.getpass("Новый пароль сотрудника (от 12 символов): ")
    if len(p) < 12 or p != getpass.getpass("Повторите: "):
        raise SystemExit("Проверьте длину и совпадение")
    salt = secrets.token_bytes(16)
    with (HOME / "access").open("xb") as f:
        f.write(salt + password(p, salt))
    print("Пароль установлен.")


def auth(p):
    data = (HOME / "access").read_bytes()
    return secrets.compare_digest(password(p, data[:16]), data[16:])


class App:
    def __init__(self, send, deployed=False):
        self.deployed = deployed
        self.guide = Guide(HOME)
        self.send = send
        db = HOME / MODE / ("bilingual-v2.sqlite" if DEMO else "base.sqlite")
        if deployed and DEMO and not db.exists() and (ROOT / "demo.sqlite").is_file():
            import shutil

            shutil.copyfile(ROOT / "demo.sqlite", db)
        self.store = Store(db)
        self.voice = Voice(ROOT)
        self.voice.on_warning = lambda lang: self.send(
            error="Микрофон қолжетімсіз. Бос орын пернесін пайдаланыңыз."
            if lang == "kk"
            else "Голосовое прерывание недоступно. Используйте пробел."
        )
        self.admin = False
        self.activity = time.monotonic()
        self.retry = 0
        self.enc = None
        self.router = None
        missing = []
        weights = ROOT / "models"
        try:
            verify(weights, {"llm", "runner", "pronunciation.json"})
            if (ROOT / "pronunciation.json").read_bytes() != (
                weights / "pronunciation.json"
            ).read_bytes():
                raise ValueError("dictionary")
            self.router = Router(weights, timeout=60)
            if deployed:
                self.router.start()  # Only the fixed prefix, in parallel with the rest of startup.
        except Exception:
            if self.router:
                self.router.close()
            self.router = None
            missing.append("Qwen")
        try:
            verify(weights, {"semantic"})
            self.enc = Encoder(weights / "semantic")
        except Exception:
            missing.append("MiniLM")
        try:
            verify(weights, {"tts-kk", "tts-ru", "activation", "giga", "vosk-ru", "vosk-kk"})
            verify(weights, {"asr"})
            self.voice.allowed = True
        except Exception:
            missing.append("ASR / TTS")
        try:
            settings = HOME / "devices.json"
            if settings.exists():
                self.voice.configure(**json.loads(settings.read_text()))
            devices = self.voice.devices()
            if not devices["output"] or not devices["input"]:
                missing.append("Микрофон / аудиошығыс")
        except Exception:
            missing.append("Звук / Дыбыс")
        self.diagnostic = (
            ("Недоступно / Қолжетімсіз · " + ", ".join(missing))
            if missing
            else "Модели проверены / Модельдер тексерілді"
        )
        if self.deployed and not DEMO and self.store.load()[0]:
            check_work(self.store.load()[1], existing=True)
        self.index = Index(
            self.store,
            self.enc,
            demo(ROOT) if DEMO and not self.store.load()[0] else None,
        )
        self.reset()

    def reset(self):
        self.guide.cancel()
        self.voice.barge_unavailable = False
        self.ctrl = Controller(
            Dialogue(self.index, DEMO, self.router), self.voice, self.send
        )

        def cleanup():
            self.guide.cancel()
            self.send(**self.guide.state(None), clear=True)

        def observed(dialog, microphone):
            if not self.guide.active:
                return ""
            hint = self.guide.observe(dialog, microphone)
            self.send(**self.guide.state(dialog.lang))
            return hint

        self.ctrl.on_finish = cleanup
        if DEMO:
            self.ctrl.on_turn = observed
            self.ctrl.d.hello = (
                self.ctrl.d.hello.replace("\n", " Тілді таңдаған соң тапсырмаларды бастау үшін 0 басыңыз.\n")
                + " После выбора языка нажмите 0 для проверки доступности."
            )
        self.ctrl.mute = not self.voice.allowed
        self.send(
            **self.guide.state(None),
            setup=not (HOME / "access").exists(),
            mute=self.ctrl.mute,
            missing=not self.voice.allowed
            or not self.router
            or not self.enc
            or "Микрофон" in self.diagnostic
            or "Звук" in self.diagnostic,
            mode=MODE,
            diag=self.diagnostic,
            version=self.index.v,
            admin=False,
        )
        today = self.index.day(demo=DEMO)
        if not DEMO and not any(
            active(m, today)
            and (
                m["type"] != "candidates"
                or any(r["campaign"] == self.index.d.get("campaign") for r in m["rows"])
            )
            for m in self.index.d["materials"]
        ):
            self.ctrl.d.hello = (
                self.ctrl.d.hello.replace("\n", " Қолданыстағы деректер жоқ.\n")
                + " Действующих материалов нет."
            )
        self.ctrl.start("приветствие")

    def guide_event(self, e):
        # Serialize against recognition, automatic session end and cancellation.
        with self.ctrl.lock:
            value = e.get("value")
            d = self.ctrl.d
            if not self.guide.active and value != "start":
                return
            if value in ("pass", "fail", "save") and e.get("step") != self.guide.revision:
                return  # A repeated keystroke must not grade the next task.
            if value == "save" and (not self.guide.consent or self.ctrl.status != READY):
                return
            lang = d.lang
            starting = value == "start" and not self.guide.active
            msg = self.guide.step(value, lang, roster=d.last.campaign)
            if starting or not self.guide.active:
                self.ctrl.cancel.set()
                rate = d.rate
                d.reset()
                d.lang, d.rate = lang, rate
            d.action = "guide"
            self.ctrl.start("", notice=msg)
            self.send(**self.guide.state(lang))

    def draft(
        self, d, msg="Черновик. Проверьте каждую запись. Жоба. Әр жазбаны тексеріңіз."
    ):
        issues = pair_report(d)
        if not DEMO:
            d = dict(d, campaign=d.get("campaign", ""))
            if issue := campaign_issue(d):
                issues.append(issue)
        self.send(draft=d, msg=msg, pairs=issues)

    def event(self, e):
        global MODE, DEMO
        self.activity = time.monotonic()
        op = e["op"]
        if op == "setup" and not (HOME / "access").exists():
            pw = e["password"]
            if len(pw) < 12 or e.get("again") != pw:
                raise ValueError(
                    "Не менее 12 символов, повторите пароль / Кемінде 12 таңба, құпиясөзді қайталаңыз"
                )
            salt = secrets.token_bytes(16)
            with os.fdopen(
                os.open(HOME / "access", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "wb",
            ) as f:
                f.write(salt + password(pw, salt))
            self.send(setup=False)
            op = "login"
        if op == "login":
            if time.monotonic() < self.retry:
                return self.send(error="Подождите пять секунд. Бес секунд күтіңіз.")
            self.retry = time.monotonic() + 5
            if not (HOME / "access").exists():
                return self.send(error="Установите пароль. Құпиясөз орнатыңыз.")
            if not auth(e["password"]):
                return self.send(error="Неверный пароль. Құпиясөз қате.")
            self.ctrl.start("esc")
            self.guide.cancel()
            self.ctrl.d.reset()
            if self.router:
                self.router.close()
            self.voice.close()
            try:
                self.send(
                    devices=self.voice.devices(),
                    settings=dict(
                        input_id=self.voice.input_id,
                        output_id=self.voice.output_id,
                        wake=self.voice.wake_enabled,
                        barge=self.voice.barge,
                    ),
                )
            except Exception:
                self.send(error="Аудио недоступно. Дыбыс жоқ.")
            self.admin = True
            self.send(admin=True, clear=True, **self.guide.state(None))
            return self.draft(
                self.index.d,
                "Жарияланған нұсқа / Опубликованная версия " + str(self.index.v),
            )
        if not self.admin:
            if op == "guide" and DEMO:
                return self.guide_event(e)
            if (op == "query" and self.deployed and self.router is None
                    and e.get("q") not in ("esc", "Русский", "Қазақша")
                    and not (e.get("q") and normalize_end(e["q"]))):
                return self.send(
                    error="Модель недоступна. Проверьте комплект. Модель қолжетімсіз. Жинақты тексеріңіз.",
                    unavailable=True,
                )
            if op == "query":
                self.ctrl.start(e.get("q"))
            if op == "mute":
                self.ctrl.start("esc")
                self.ctrl.mute = e["value"]
                self.ctrl.start("приветствие")
            if op == "touch":
                self.ctrl.touch()
            return
        if op == "exit":
            self.admin = False
            self.reset()
        elif op == "devices":
            options = {k: e[k] for k in ("input_id", "output_id", "wake", "barge")}
            self.voice.configure(**options)
            (HOME / "devices.json").write_text(json.dumps(options))
            self.send(msg="Настройки сохранены. Баптаулар сақталды.")
        elif op == "mode":
            target = "work" if DEMO else "demo"
            (HOME / target).mkdir(mode=0o700, exist_ok=True)
            store = Store(
                HOME
                / target
                / ("bilingual-v2.sqlite" if target == "demo" else "base.sqlite")
            )
            if target == "work" and store.load()[0]:
                check_work(store.load()[1], existing=True)
            ix = Index(
                store,
                self.enc,
                demo(ROOT) if target == "demo" and not store.load()[0] else None,
            )
            MODE = target
            DEMO = MODE == "demo"
            self.index, self.store = ix, store
            self.admin = False
            self.reset()
        elif op == "import":
            path = Path(e["path"])
            if e["kind"] == "bundle":
                return self.draft(import_bundle(path, MODE, HOME, e.get("trusted", "")))
            m = read(path, e["kind"], e.get("lang"), e.get("pair") or None)
            d = e["data"]
            d["materials"] = [x for x in d["materials"] if x["id"] != m["id"]] + [m]
            self.draft(
                d,
                "Черновик. Укажите источник и редакцию. Жоба. Дереккөз бен редакцияны көрсетіңіз.",
            )
        elif op == "export":
            p = HOME / MODE / ("base-" + str(self.index.v) + ".json")
            fingerprint = export_bundle(p, MODE, self.index.d, HOME)
            self.send(
                msg="Экспорт / Экспорт · " + str(p) + " · SHA256 · " + fingerprint
            )
        elif op == "rollback":
            v, d, _ = self.store.load(True)
            if not v:
                raise ValueError("Алдыңғы нұсқа жоқ / Нет предыдущей версии")
            self.draft(
                d,
                "Кері қайтаруды бекітіңіз / Подготовлен откат к версии "
                + str(v)
                + ". Утвердите для публикации.",
            )
        elif op in ["check", "publish"]:
            d = e["data"]
            before = copy.deepcopy(d)
            validate(d)
            pending = sum(
                1 for m in d["materials"] for r in m["rows"] if r.get("review")
            )
            if op == "check" or d != before or not e.get("approve"):
                return self.draft(
                    d,
                    f"Қайта тексеруге жіберілген FAQ / FAQ на пересмотре и вне поиска — {pending}. Проверьте изменения и утвердите.",
                )
            if self.deployed and not DEMO:
                check_work(d)
            self.index = Index(self.store, self.enc, d)
            self.send(version=self.index.v)
            self.draft(
                d, "Жарияланды / Индекс опубликован. Версия " + str(self.index.v)
            )
        elif op == "audio":
            self.voice.diagnose(threading.Event(), lambda s: self.send(msg=s))
            self.send(
                msg="Подтвердите слышимость в наушниках. Құлаққаптан естілетінін растаңыз."
            )

    def loop(self, events):
        while True:
            try:
                e = events.get(timeout=0.25)
                if e is None:
                    break
                self.event(e)
            except queue.Empty:
                if not self.admin:
                    self.ctrl.tick()
                elif time.monotonic() - self.activity > 600:
                    self.event(dict(op="exit"))
            except Exception as ex:
                self.send(
                    error=str(ex)
                    if type(ex) == ValueError
                    else "Ошибка. Проверьте файл, поля, модели и аудиоустройства. Файлды, өрістерді, модельдер мен дыбыс құрылғыларын тексеріңіз."
                )
        with self.ctrl.lock:
            self.ctrl.cancel.set()
            self.guide.cancel()
        self.voice.close()
        if self.router:
            self.router.close()


def desktop():
    events = queue.Queue()
    lock = threading.Lock()

    def run():
        if events.get() is not None:
            App(send, True).loop(events)

    if WIN:
        import webview

        class Api:
            def post(self, e):
                if e["op"] == "import":
                    paths = w.create_file_dialog(webview.OPEN_DIALOG)
                    if not paths:
                        return
                    e["path"] = paths[0]
                events.put(e)

        w = webview.create_window(
            "Самғай",
            html=(ROOT / "index.html").read_text("utf8"),
            js_api=Api(),
            width=1024,
            height=780,
        )

        def send(**x):
            with lock:
                w.evaluate_js("receive(" + json.dumps(x) + ")")

        w.events.closed += lambda: events.put(None)
        webview.start(run, gui="edgechromium", private_mode=True)
    else:
        host = ROOT / "Host"
        if not host.exists():
            host = ROOT / "dist/Host"
        p = subprocess.Popen(
            [host, ROOT / "index.html"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            encoding="utf8",
        )

        def send(**x):
            with lock:
                if p.poll() is None:
                    p.stdin.write(json.dumps(x) + "\n")
                    p.stdin.flush()

        def reader():
            for line in p.stdout:
                events.put(json.loads(line))
            events.put(None)

        threading.Thread(target=reader, daemon=True).start()
        try:
            ready = events.get(timeout=12)
        except queue.Empty:
            p.kill()
            p.wait()
            raise SystemExit(
                "Нет ответа от WebKit. Проверьте доступ к рабочему столу или используйте --console."
            )
        if ready is not None:
            App(send, True).loop(events)
        if p.wait():
            raise SystemExit("Окно macOS не открылось.")


def main():
    if "--voice-worker" in sys.argv:
        from speech import worker

        return worker(ROOT)
    if "--self-check" in sys.argv or "--probe" in sys.argv:
        from checks import check

        return check(
            ROOT,
            "--probe" in sys.argv,
            Path(sys.argv[sys.argv.index("--samples") + 1])
            if "--samples" in sys.argv
            else None,
        )
    (HOME / MODE).mkdir(mode=0o700, parents=True, exist_ok=True)
    if "--init" in sys.argv:
        return init()
    if "--console" in sys.argv:

        def output(**e):
            if e.get("text"):
                print(e["text"], flush=True)
            if e.get("error"):
                print(e["error"])

        app = App(output, True)
        for line in sys.stdin:
            while app.ctrl.status != "Готово":
                time.sleep(0.02)
            app.ctrl.start(line.strip() or None)
        while app.ctrl.status != "Готово":
            time.sleep(0.02)
        app.voice.close()
        if app.router:
            app.router.close()
    else:
        desktop()


if __name__ == "__main__":
    raise SystemExit(main())
