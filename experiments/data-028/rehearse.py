"""Verify the unpacked 0.2.8 data kit against both ZIPs, replay updates and F6 offline."""

import argparse
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = ROOT / "build"
EVIDENCE = ROOT / "evidence"
RELEASE = ROOT / "dist/release"
KIT = RELEASE / "data"
ARCHIVES = EVIDENCE / "archives.json"
SCRIPT = ROOT / "scripts/data_rehearsal.py"
LEGAL = ROOT / "scripts/legal_subpoints_check.py"
READING = HERE / "verify_reading.py"
NAME = "0.2.8"
MAC = "Samgai-macOS-arm64.zip"
WIN = "Samgai-Windows-x64.zip"
MODES = ("standalone", "semantic")
IDENTITY = "data-028-identity.json"
DOC = "DATA-REHEARSAL-028.md"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def inventory():
    return {
        p.relative_to(KIT).as_posix(): sha(p)
        for p in sorted(KIT.rglob("*"))
        if p.is_file()
    }


def hash_map(files):
    return hashlib.sha256(
        json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_inputs(opts):
    files = inventory()
    previous = load(EVIDENCE / "data-027-identity.json")
    old = load(EVIDENCE / "data-027-standalone.json")["files"]
    require(
        len(files) == 26 and files.keys() == old.keys(),
        "kit inventory changed, check content before replay",
    )
    require(files["engine.py"] != old["engine.py"], "engine is still 0.2.7")
    require(sha(SCRIPT) == previous["script_sha256"], "rehearsal runner changed")
    locked = load(opts.validated)
    for module in ("engine.py", "session.py", "models.py", "voice_worker.py"):
        require(sha(ROOT / module) == locked[module], ("source validation", module))
    for module in ("engine.py", "materials.py", "ru.py"):
        require(files[module] == sha(ROOT / module), ("packaged module", module))
    require(
        sha(KIT / "review/manifest.json") == sha(ROOT / "data/review/manifest.json"),
        "snapshot identity",
    )
    pdf = {}
    for entry in load(KIT / "review/manifest.json")["items"]:
        name = entry["file"]
        require(name == Path(name).name and name.endswith(".pdf"), name)
        pdf[name] = sha(ROOT / "incoming/review" / name)
        require(pdf[name] == entry["sha256"], name)
    require(
        pdf == previous["pdf_sha256"] and len(pdf) == 4,
        "pinned source dates or PDF content changed",
    )
    paths = {MAC: opts.mac, WIN: opts.windows}
    records = load(ARCHIVES)
    require(
        plistlib.loads((paths[MAC].parent / "Info.plist").read_bytes())[
            "CFBundleShortVersionString"
        ]
        == NAME,
        "wrong macOS app version",
    )
    for file, folder in paths.items():
        manifest = folder / "models/manifest.json"
        require(sha(manifest) == records[file]["manifest_sha256"], (file, "manifest"))
        require(
            load(manifest)["files"]["pronunciation.json"]["revision"] == NAME,
            (file, "version"),
        )
        require(
            (RELEASE / file).stat().st_size == records[file]["bytes"],
            (file, "ZIP size"),
        )
        require(
            records[file]["sha256"]
            != previous["archives"][file]["zip_sha256_measured"],
            (file, "old ZIP"),
        )
        require(
            sha(folder / "demo.sqlite")
            == files["demo.sqlite"]
            == records[file]["demo_sha256"],
            (file, "demo"),
        )
    require(
        sha(RELEASE / "models/manifest.json") == records[MAC]["manifest_sha256"],
        "release manifest",
    )
    identity = {
        "version": NAME,
        "scope": "macOS Python kit and isolated dialogue, both archives and unpacked data, no native Windows or GUI run",
        "archive_protocol_sha256": sha(ARCHIVES),
        "script_sha256": sha(SCRIPT),
        "models_script_sha256": sha(ROOT / "models.py"),
        "engine_sha256": files["engine.py"],
        "session_sha256": sha(ROOT / "session.py"),
        "voice_worker_sha256": sha(ROOT / "voice_worker.py"),
        "kit_files_sha256": hash_map(files),
        "changed_since_027": [name for name in files if files[name] != old[name]],
        "protocol_sha256": {},
        "archives": {},
        "mac_version": NAME,
        "pdf_sha256": pdf,
        "validation_sha256": sha(opts.validated),
        "runner_sha256": sha(Path(__file__)),
        "legal_script_sha256": sha(LEGAL),
    }
    for f, digest in (
        ("models.py", identity["models_script_sha256"]),
        ("session.py", identity["session_sha256"]),
        ("voice_worker.py", identity["voice_worker_sha256"]),
    ):
        require(sha(paths[WIN] / f) == digest, ("Windows", f))
    return paths, records, files, identity


def check_zip(file, folder, record):
    prefix = "Samgai.app/Contents/Resources/" if file == MAC else "Samgai/"
    manifest = folder / "models/manifest.json"
    semantic = {}
    runtime = load(manifest)["files"]
    for name in [
        "semantic/model_quantized.onnx",
        "semantic/tokenizer.json",
        "pronunciation.json",
    ]:
        require(
            sha(folder / "models" / name)
            == sha(RELEASE / "models" / name)
            == runtime[name]["sha256"],
            (file, name),
        )
        if name.startswith("semantic/"):
            semantic[name] = runtime[name]["sha256"]
    require(
        sha(folder / "pronunciation.json") == runtime["pronunciation.json"]["sha256"],
        (file, "speech dictionary"),
    )
    keys = [
        "demo.sqlite",
        "models/manifest.json",
        "models/pronunciation.json",
        "pronunciation.json",
    ]
    keys.extend("models/" + key for key in semantic)
    if file == WIN:
        for name in [
            "engine.py",
            "materials.py",
            "ru.py",
            "session.py",
            "models.py",
            "voice_worker.py",
        ]:
            keys.append(name)
            require(sha(folder / name) == sha(ROOT / name), (file, name))
    members = {}
    with zipfile.ZipFile(RELEASE / file) as z:
        for key in keys:
            member = prefix + key
            require(z.namelist().count(member) == 1, (file, "ambiguous member", member))
            with z.open(member) as f:
                members[member] = hashlib.file_digest(f, "sha256").hexdigest()
            require(members[member] == sha(folder / key), (file, key))
    measured = sha(RELEASE / file)
    require(measured == record["sha256"], (file, "whole ZIP digest"))
    print(file, measured, flush=True)
    return {
        "zip_sha256_from_archives_json": record["sha256"],
        "zip_sha256_measured": measured,
        "manifest_sha256": sha(manifest),
        "demo_sha256": sha(folder / "demo.sqlite"),
        "semantic_sha256": semantic,
        "zip_member_sha256": members,
        "pronunciation_revision": runtime["pronunciation.json"]["revision"],
        "pronunciation_sha256": runtime["pronunciation.json"]["sha256"],
    }


WORKER = """import runpy,sys
from pathlib import Path
main=runpy.run_path(sys.argv[1])['main']
main.__globals__['OUT']=Path(sys.argv[2])
sys.argv=[sys.argv[1]]+(['--semantic'] if sys.argv[3]=='semantic' else [])
main()
"""


def run_child(temp, *args):
    subprocess.run(
        [sys.executable, "-I", "-B", *args],
        env={**os.environ, "TMPDIR": str(temp)},
        cwd=ROOT,
        check=True,
    )


def replay(temp, files, identity):
    for mode in MODES:
        run_child(temp, "-c", WORKER, SCRIPT, temp, mode)
        name = f"data-028-{mode}.json"
        p = temp / name
        (temp / (mode + ".json")).rename(p)
        r = load(p)
        old = load(EVIDENCE / f"data-027-{mode}.json")
        require(r["files"] == files and not r["network_events"], ("kit or audit", mode))
        for field in ("quotes", "review", "demo", "python", "network_events"):
            require(r[field] == old[field], ("changed finding", field, mode))
        identity["protocol_sha256"][name] = sha(p)
    legal = temp / "law.json"
    reading = temp / "reading.json"
    run_child(temp, LEGAL, "--engine-dir", KIT, "--output", legal)
    run_child(
        temp,
        READING,
        "--legal",
        legal,
        "--source",
        ROOT,
        "--kit",
        KIT,
        "--output",
        reading,
    )
    identity["reading"] = load(reading)
    require(identity["reading"]["status"] == "PASS", "active source")
    require(
        identity["reading"]["module_sha256"]["session.py"]
        == identity["session_sha256"],
        "session digest",
    )
    require(
        identity["reading"]["module_sha256"]["voice_worker.py"]
        == identity["voice_worker_sha256"],
        "voice_worker digest",
    )


def render_doc(identity):
    today = datetime.fromisoformat(identity["checked_utc"]).astimezone(
        timezone(timedelta(hours=5))
    )
    months = [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ]
    date = f"{today.day} {months[today.month - 1]} {today.year} года"
    previous = (EVIDENCE / "DATA-REHEARSAL-027.md").read_text("utf8")
    old = load(EVIDENCE / "data-027-identity.json")
    changes = ", ".join(f"`{k}`" for k in identity["changed_since_027"])
    doc = previous.replace("0.2.7", NAME).replace("data-027-", "data-028-")
    doc = doc.replace("17 декабря 2026 года", date)
    doc = doc.replace(
        "В комплекте из 26 файлов по сравнению с 0.2.6 есть изменения в `engine.py`.",
        "В комплекте из 26 файлов по сравнению с 0.2.7 есть изменения в "
        + changes
        + ".",
    )
    doc = doc.replace(old["kit_files_sha256"], identity["kit_files_sha256"]).replace(
        old["engine_sha256"], identity["engine_sha256"]
    )
    start = doc.index("## Что читает F6")
    end = doc.index("## Привязка результатов")
    doc = (
        doc[:start]
        + """## Что читает F6

Отдельная проверка использует движок из комплекта и контроллер диалога из исходников этой же версии. Нажатия клавиш моделировались соответствующими текстовыми командами. Проверялись исходные строки материалов, дата редакции и ссылка для каждого языка. Результаты и контрольные суммы каждого полного текста хранятся в поле `reading` [протокола сопоставления](data-028-identity.json).

| Проверка | RU | KK |
|---|---:|---:|
| Полная статья, заголовок и все действующие строки | 136/136 | 136/136 |
| Текст самостоятельного пункта и ссылка на его первую действующую строку | 498/498 | 498/498 |
| Полная статья по просьбе «со всеми пунктами» после отдельного пункта, повтор и ссылка до и после смены языка | 498/498 | 498/498 |
| Отказ выдавать цитату из статьи 113-1 как пункт 2 статьи 133, затем полное чтение статьи с условием | 1/1 | 1/1 |
| Точное чтение отдельного подпункта с вводными условиями | 347/367 | 347/367 |
| Отказ при неоднозначной нумерации без ссылки на чужой пункт | 20 | 20 |

В 113 статьях на каждом языке есть самостоятельные нумерованные пункты. После каждого из них отдельно проверена просьба «Прочитайте всю статью со всеми пунктами» или «Бапты барлық тармағымен бірге толық оқыңыз». Текст ответа сверялся с заголовком и строками импорта. После смены языка команда повтора читала соответствующий текст второй редакции. Подсчёт исключает номер 2 во вложенной цитате статьи 133.

Для каждого из 347 однозначных подпунктов на язык подтверждена цепочка чтения. F6 называет конкретный подпункт. F7 раскрывает всю статью, F2 воспроизводит её, а F6 указывает номер статьи и диапазоны действующих строк. После смены языка F2 и F6 снова проверяются по тексту и номерам строк перевода. Из ссылки исключены пропуски и редакционные примечания. Нумерация относится к строкам импорта, страницы PDF указаны отдельно. По 20 ссылкам на каждом языке выбор подпункта невозможен из-за повторов нумерации или неоднозначной структуры списка.

## Как повторить

Нужны рабочее окружение Python, два ZIP, обе распаковки, `dist/release/data`, архивные PDF и черновик из `incoming/review`, протоколы 0.2.7, паспорт проверенной версии и скрипты из каталога сборки. В рабочем дереве сборки из корня проекта выполните команду с новым именем выходной папки.

```sh
.venv/bin/python -I -B experiments/data-028/rehearse.py --output another-run
```

Скрипт помещает четыре файла в `experiments/data-028/another-run`. Повтор использует новый ключ во временной папке и отличается временем и хешами протоколов. Для повторной проверки уже полученных файлов без запуска моделей используйте `--verify evidence` вместо `--output another-run`. Скрипты проверки сборки и сохранённые PDF не требуются для обычной работы приложения.

"""
        + doc[end:]
    )
    doc = doc.replace(
        "`session.py` и `models.py`. Их хеши",
        "`session.py`, `models.py` и `voice_worker.py`. Их хеши",
    )
    doc = doc.replace(
        " При инициализации ONNX Runtime сообщил, что сохраняет идентификатор устройства телеметрии в памяти из-за невозможности записать его на диск.",
        "",
    )
    require(
        identity["kit_files_sha256"] in doc
        and identity["engine_sha256"] in doc
        and date in doc
        and "0.2.5" not in doc
        and "0.2.6" not in doc
        and "data-027-" not in doc
        and doc.count("## Что читает F6") == 1
        and "voice_worker.py" in doc,
        "report template mismatch",
    )
    return doc


def write_doc(temp, identity):
    (temp / DOC).write_text(render_doc(identity), "utf8")


def verify_report(report, files, identity):
    actual = load(report / IDENTITY)
    require(actual["reading"]["version"] == NAME, "wrong reading version")
    require(
        set(actual["reading"]["module_sha256"])
        == {"session.py", "voice_worker.py", "engine.py", "materials.py", "ru.py"},
        "reading modules",
    )
    for k, v in identity.items():
        if k != "protocol_sha256":
            require(actual[k] == v, ("identity", k))
    require(
        actual["reading"]["verification_script_sha256"] == sha(READING),
        "reading script changed",
    )
    require(
        actual["reading"]["draft_sha256"]
        == sha(ROOT / "incoming/review/law.pending.json"),
        "draft changed",
    )
    for module, h in actual["reading"]["module_sha256"].items():
        require(sha(ROOT / module) == h, ("reading source", module))
    for mode in MODES:
        name = f"data-028-{mode}.json"
        protocol = load(report / name)
        require(sha(report / name) == actual["protocol_sha256"][name], name)
        require(protocol["files"] == files and not protocol["network_events"], name)
        old = load(EVIDENCE / f"data-027-{mode}.json")
        require(
            all(
                protocol[k] == old[k]
                for k in ("quotes", "review", "demo", "python", "network_events")
            ),
            ("rehearsal mismatch", mode),
        )
    require(actual["reading"]["status"] == "PASS", "active references")
    prior = load(EVIDENCE / "data-027-identity.json")["reading"]
    draft = load(ROOT / "incoming/review/law.pending.json")
    require(
        actual["reading"]["draft_sha256"] == prior["draft_sha256"]
        and set(actual["reading"]["languages"]) == {"ru", "kk"},
        "bilingual draft changed",
    )
    for lang in ("ru", "kk"):
        result = actual["reading"]["languages"][lang]
        expanded = result["all_points_after_point"]
        expected = {}
        material = next(m for m in draft["materials"] if m["lang"] == lang)
        for row in material["rows"]:
            a, p = row["article"], row["point"]
            if row["note"] or not p or not row["text"] or (a, p) == ("133", "2"):
                continue
            if p not in expected.setdefault(a, []):
                expected[a].append(p)
        require(
            all(result[k] == value for k, value in prior["languages"][lang].items())
            and expanded == expected
            and set(expanded) <= result["articles"].keys()
            and "133" not in expanded,
            (lang, "article identity and expansion"),
        )
        require(
            (
                len(result["articles"]),
                result["point_count"],
                result["embedded_refusals"],
                result["subpoint_count"],
                result["refusals"],
                len(expanded),
                sum(map(len, expanded.values())),
            )
            == (136, 498, 1, 347, 20, 113, 498),
            lang,
        )
    doc = (report / DOC).read_text("utf8")
    require(
        NAME in doc
        and doc == render_doc(actual)
        and actual["kit_files_sha256"] in doc
        and actual["engine_sha256"] in doc,
        "report",
    )
    for path in re.findall(r"\]\(([^)]+)\)", doc):
        if not path.startswith("https:"):
            require((report / path).is_file() or (EVIDENCE / path).is_file(), path)
    for name in (IDENTITY, DOC, *actual["protocol_sha256"]):
        blob = (report / name).read_bytes()
        require(not re.search(rb"/Users/|-----BEGIN ", blob), ("sensitive data", name))
        print(hashlib.sha256(blob).hexdigest(), name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mac",
        type=Path,
        default=BUILD
        / f"Проверка {NAME} macOS/Новый пользователь/Samgai.app/Contents/Resources",
    )
    parser.add_argument(
        "--windows",
        type=Path,
        default=BUILD / "Чистая проверка Windows 0.2.8/Новый пользователь/Samgai",
    )
    parser.add_argument("--validated", type=Path, default=BUILD / "028-validated.json")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--output",
        type=Path,
        default=Path("result"),
        help="New directory inside experiments/data-028",
    )
    group.add_argument(
        "--verify", type=Path, help="Verify an existing report without running models"
    )
    group.add_argument(
        "--preflight",
        action="store_true",
        help="Verify archives and extracted data without running models",
    )
    opts = parser.parse_args()
    dest = (HERE / opts.output).resolve()
    if not opts.verify and not opts.preflight:
        require(
            dest.parent == HERE and not dest.exists(),
            "Select a new output directory inside experiments/data-028",
        )
    paths, records, files, identity = validate_inputs(opts)
    for file, folder in paths.items():
        identity["archives"][file] = check_zip(file, folder, records[file])
    print("Verified kit", identity["kit_files_sha256"], flush=True)
    if opts.preflight:
        return
    if opts.verify:
        verify_report(opts.verify, files, identity)
        return
    with tempfile.TemporaryDirectory(dir=HERE) as work:
        temp = Path(work)
        replay(temp, files, identity)
        require(
            sha(ARCHIVES) == identity["archive_protocol_sha256"]
            and inventory() == files,
            "data changed during rehearsal",
        )
        identity["checked_utc"] = datetime.now(UTC).isoformat()
        (temp / IDENTITY).write_text(
            json.dumps(identity, ensure_ascii=False, indent=2) + "\n", "utf8"
        )
        write_doc(temp, identity)
        verify_report(temp, files, identity)
        ready = temp / "ready"
        ready.mkdir()
        for name in (IDENTITY, DOC, *identity["protocol_sha256"]):
            (temp / name).rename(ready / name)
        ready.rename(dest)
    print("PASS", dest)


if __name__ == "__main__":
    main()
