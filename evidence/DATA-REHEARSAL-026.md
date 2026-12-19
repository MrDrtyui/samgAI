# Samgai 0.2.6 · Проверка обновлений от 16 декабря 2026 года

**Пройдены обе проверки комплекта подготовки данных на macOS.** Для проверки использовалась копия `dist/release/data` с действующим движком 0.2.6. Из 26 файлов этого комплекта относительно 0.2.5 изменился только `engine.py`. Рабочие данные не публиковались. Нативный импорт через окно приложения остаётся непроверенным на обеих ОС.

| Протокол | Объект | Результат |
|---|---|---|
| [Проверка без векторов](data-026-standalone.json) | Два импорта из четырёх сохранённых PDF, сверка цитат, подпись и откат учебного пакета с FTS5 | PASS |
| [Проверка с MiniLM](data-026-semantic.json) | Повтор всех операций с пересчётом векторов учебной базы | PASS |
| [Сопоставление файлов](data-026-identity.json) | Оба ZIP и файлы из двух распакованных приложений, включая демобазу, модель поиска, токенизатор и словарь произношения | SHA-256 совпали |

## Что показала сверка

Для четырёх снимков из [реестра](../data/review/manifest.json) контрольные суммы совпали. Сборщик распознал все четыре файла как новые, затем как неизменённые. У обеих языковых версий закона от 12 июля 2026 года и у обеих версий документа о границах участков Павлодара от 19 октября 2026 года сохранён статус `review`. В Павлодаре требуется сверить расхождение по № 66 и повтор № 582 в русской редакции. Дата последней публикации на сайте при этой проверке не запрашивалась.

Из сохранённых PDF закона независимо извлечён весь пункт 1 статьи 42. После нормализации пробельных символов совпали вводная часть и пять подпунктов по порядку. Ответ на запрос из временного индекса побайтно совпал с шестью импортированными абзацами. Проверены ссылка на источник и дата редакции. В обоих прогонах цитаты закона сверялись в отдельном индексе без векторов.

| Язык | Страницы PDF | Строки импорта | Знаков | SHA-256 текста ответа |
|---|---|---|---:|---|
| RU | [52](https://old.adilet.zan.kz/files/pdf/104/z950002464_.12-07-2026.rus.pdf#page=52) | 621–626 | 711 | `68ce0031c8683fdf397fc79a4e6d76ba114a7fccb8b8c27c2349518364a1af6b` |
| KK | [52–53](https://old.adilet.zan.kz/files/pdf/904/z950002464_.12-07-2026.kaz.pdf#page=52) | 623–628 | 696 | `719f121fa8e77ec7547b854f4f6fbf98d38ce4caf259155fff54ef4802d3d117` |

## Перенос учебного обновления

1. Две копии `demo.sqlite` открыты как базы издателя и получателя. В копии издателя к памятке добавлена учебная статья 5. После импорта одного языка обнаружено расхождение редакций. После импорта обоих языков все шесть зависимых FAQ исключены из поиска до повторной проверки. Проверка рабочего режима отклонила учебные данные.
2. У получателя отклонены пакет без доверенного отпечатка, пакет другого режима, неподписанный официальный черновик, пакет с изменением одного бита подписи и пакет с подменой смещения местного времени. Версия 1 осталась прежней. Корректная подпись дала черновик. Закрытый ключ издателя оставался в его временном каталоге.
3. После подтверждения и повторного открытия версии 2 новая статья найдена на двух языках с правильной датой редакции. Откат записан как версия 3. Восстановлено содержимое версии 1, статья 5 исчезла из выдачи и FTS5. В прогоне с MiniLM размеры матриц составили 22 × 384 и 32 × 384 соответственно. Векторы после отката побайтно совпали с исходными.
4. В версиях 2 и 3 на обоих языках проверены уточнение города для участка № 123 и адрес в Янтарске. В 23:59:59 31 декабря 2030 года учебный список содержит имена Алина Сказочная и Данияр Облачный в порядке справочника. В 00:00:00 по UTC+05:00 движок вернул ответ типа `empty` без ссылки на список.

## Как повторить

Из корня проекта нужны готовая поставка, локальное окружение Python и четыре сохранённых PDF из `incoming/review/`. Следующие команды используют новый каталог для каждого повтора. Путь вывода и временные переменные задаются до запуска исходной функции проверки.

```sh
set -eu
out="$(mktemp -d "$PWD/build/data-026-repeat.XXXXXX")"
for mode in standalone semantic
do
  TMPDIR="$out" .venv/bin/python -I -B - "$out" "$mode" <<'PY'
import pathlib, runpy, sys
main = runpy.run_path('scripts/data_rehearsal.py')['main']
dest, mode = pathlib.Path(sys.argv[1]), sys.argv[2]
main.__globals__['OUT'] = dest
sys.argv = ['scripts/data_rehearsal.py'] + (['--semantic'] if mode == 'semantic' else [])
main()
(dest / f'{mode}.json').rename(dest / f'data-026-{mode}.json')
PY
done
```

При сравнении результатов повторного запуска исключите поле времени `utc`. Файлы приложения и старая репетиция не перезаписываются. Семантический прогон дополнительно использует `models.sha` из исходников. Рабочая среда — macOS 27.0.1 arm64, Python 3.12.16, SQLite 3.55.0, pypdf 6.21.3, cryptography 50.0.2, NumPy 2.5.4, ONNX Runtime 1.31.1, tokenizers 0.23.3.

Для повторной сверки двух распакованных комплектов из того же рабочего каталога выполните следующий фрагмент. Каталоги с пробелами и кириллицей создаются на этапе `extract` полного прогона. Один раз распакованные копии здесь только читаются.

```sh
.venv/bin/python -I -B - <<'PY'
import hashlib, json, plistlib, zipfile
from pathlib import Path

def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

base = Path("dist/release")
archives = json.loads(Path("evidence/archives.json").read_bytes())
paths = {
    "Samgai-macOS-arm64.zip": "Проверка 0.2.6 macOS/Новый пользователь/Samgai.app/Contents/Resources",
    "Samgai-Windows-x64.zip": "Чистая проверка Windows/Новый пользователь/Samgai",
}
for name, folder in paths.items():
    root = Path("build") / folder
    assert sha(base / name) == archives[name]["sha256"]
    if "macOS" in name:
        assert plistlib.loads((root.parent / "Info.plist").read_bytes())["CFBundleShortVersionString"] == "0.2.6"
    manifest = root / "models/manifest.json"
    assert sha(manifest) == archives[name]["manifest_sha256"]
    assert sha(root / "demo.sqlite") == sha(base / "data/demo.sqlite") == archives[name]["demo_sha256"]
    files = json.loads(manifest.read_bytes())["files"]
    assert files["pronunciation.json"]["revision"] == "0.2.6"
    for key in ("semantic/model_quantized.onnx", "semantic/tokenizer.json", "pronunciation.json"):
        assert sha(root / "models" / key) == sha(base / "models" / key) == files[key]["sha256"]
    assert sha(root / "pronunciation.json") == files["pronunciation.json"]["sha256"]
    prefix = "Samgai.app/Contents/Resources/" if "macOS" in name else "Samgai/"
    targets = ["demo.sqlite", "models/manifest.json", "pronunciation.json",
               "models/pronunciation.json", "models/semantic/model_quantized.onnx",
               "models/semantic/tokenizer.json"]
    if "Windows" in name:
        for key in ("engine.py", "materials.py", "ru.py"):
            assert sha(root / key) == sha(base / "data" / key) == sha(Path(key))
            targets.append(key)
    with zipfile.ZipFile(base / name) as archive:
        for key in targets:
            assert archive.namelist().count(prefix + key) == 1
            with archive.open(prefix + key) as stream:
                assert hashlib.file_digest(stream, "sha256").hexdigest() == sha(root / key)
    print(name, "OK")
kit = base / "data"
assert sha(Path("engine.py")) == sha(kit / "engine.py")
files = {p.relative_to(kit).as_posix(): sha(p) for p in kit.rglob("*") if p.is_file()}
identity = json.loads(Path("evidence/data-026-identity.json").read_bytes())
assert hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest() == identity["kit_files_sha256"]
for key, digest in identity["pdf_sha256"].items():
    assert sha(Path("incoming/review") / key) == digest
for key, digest in identity["protocol_sha256"].items():
    assert sha(Path("evidence") / key) == digest
assert sha(Path("scripts/data_rehearsal.py")) == identity["script_sha256"]
assert sha(Path("models.py")) == identity["models_script_sha256"]
assert sha(Path("evidence/archives.json")) == identity["archive_protocol_sha256"]
PY
```

## Привязка результатов к поставке

Хеш движка из проверенного комплекта — `e231eb2a99f46be078d25f61c498800f7dc442f8d2e4fc056b02aee7608cfad4`. SHA-256 набора из 26 файлов — `ed9d68246cdaee77f8a83480ccda90799d35afaadce8ed6f71cff371dc7832fd`. Хеш рассчитан по полю `files` через `json.dumps(files, sort_keys=True, separators=(",", ":")).encode()`. Для каждого распакованного пакета проверены хеши `demo.sqlite`, `models/manifest.json` и перечисленных в манифесте файлов `semantic/`. Хеши ZIP рассчитаны заново и совпали с [протоколом распаковки](archives.json). В файле `Info.plist` приложения для macOS указана версия Samgai 0.2.6. В обоих манифестах для словаря произношения также указана редакция 0.2.6. Обе копии словаря побайтно совпадают с `dist/release/models/pronunciation.json`. Сверены также файлы внутри ZIP и после распаковки. В обеих поставках проверены демобаза, манифест, MiniLM, токенизатор и обе копии словаря. В Windows дополнительно проверены `engine.py`, `materials.py` и `ru.py`. Их хеши совпали с исходниками и комплектом подготовки данных. В приложении macOS исходный файл `engine.py` отдельно не поставляется. Для него проверено совпадение между исходниками проекта и комплектом подготовки данных. Сверка этих хешей выполнялась отдельно от двух командных прогонов. Контрольные суммы четырёх исходных PDF перечислены в протоколе сопоставления файлов.

## Границы проверки

Проверка имён охватывает написание и порядок двух записей в ответе движка. Звучание имён и распознавание фамилий с голоса здесь не испытывались. Инструменты работали во временных каталогах без профилей приложения, Qwen, микрофона и пользователей. В обоих запусках проверка блокировала попытки вызвать `socket.*`, `urllib.Request` и `http.client.connect` в Python. Таких событий не зарегистрировано. При инициализации ONNX Runtime сообщил, что сохраняет идентификатор устройства телеметрии в памяти из-за невозможности записать его на диск. Наблюдение за сетевыми обращениями нативных процессов на уровне ОС, проверка действительности правовых норм, одобрение комиссии, перенос между физическими компьютерами и запуск Windows в проверку не входили.
