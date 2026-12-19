"""Replay metrics and provide paired case-bootstrap intervals, no model loading."""
from run import (
    DEV, HOLD, LANG, DIR, MODES, PENALTIES, binding,
    choose, dump, examples, fetch, need, normalize, np,
    numbers, score, sha, totals, sys,
)

BASE = "base/b0"
MODENAMES = [f"{feature}/b{value:g}" for feature in MODES for value in PENALTIES]


def paired(rows, candidate):
    """Bootstrap whole cases within each voice, preserving multi-turn dependence."""
    by_group = {}
    for item, readings in rows:
        lang, case = item["voice"], item["case"]
        current, previous = readings[candidate], readings[BASE]
        values = by_group.setdefault(lang, {}).setdefault(case, [0, 0])
        values[0] += current["edits"] - previous["edits"]
        values[1] += previous["words"]
    rng = np.random.Generator(np.random.PCG64(20261217))
    resampled = np.zeros((4096, 2), dtype=np.int64)
    for group in by_group.values():
        x = np.asarray(list(group.values()))
        draw = rng.integers(len(x), size=(len(resampled), len(x)))
        resampled += x[draw].sum(axis=1)
    delta = (100 * resampled[:, 0]) / resampled[:, 1]
    change = {"ci95_pp": [float(x) for x in np.quantile(delta, [.025, .975])]}
    for key, good, bad in [
        ("edits", "wer_worse", "wer_better"),
        ("match", "numbers_won", "numbers_lost"),
        ("wrong", "new_wrong_numbers", "removed_wrong_numbers"),
        ("inserted", "new_intrusions", "removed_intrusions"),
        ("exact", "new_exact", "lost_exact"),
        ("empty", "new_empty", "removed_empty"),
        ("path_match", "roles_won", "roles_lost"),
    ]:
        change[good] = [x["key"] for x, d in rows if d[candidate][key] > d[BASE][key]]
        change[bad] = [x["key"] for x, d in rows if d[candidate][key] < d[BASE][key]]
    return change


def heading(title):
    return [
        "", f"## {title}", "",
        "| Язык | Настройка | WER | Целиком | Без текста | Числа верно | Подмена | Пропуск | Вставка |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]


def metric(lang, name, row):
    return (
        f"| {lang.upper()} | {name} | {100 * row['wer']:.2f}% "
        f"({row['edits']}/{row['words']}) | {row['exact']} | {row['empty']} | "
        f"{row['match']}/{row['numbers']} | {row['wrong']} | {row['missing']} | {row['inserted']} |"
    )


def path(s):
    """Auxiliary diagnostic: ordered normalized values with legal roles if present."""
    import re
    roles = []
    for tok in re.findall(r"\d+(?:-\d+)*|[^\W\d_]+", s):
        if tok[0].isdigit():
            roles.append(tok)
        elif tok.startswith(("подпункт", "тармақша")) or tok in {"пп", "подп"}:
            roles.append("subpoint")
        elif tok.startswith(("пункт", "тармақ", "тармағ")):
            roles.append("point")
        elif tok.startswith(("стать", "бап", "баб")):
            roles.append("article")
    return roles


def collect():
    lock = fetch(DIR / "selection.json")
    index = DIR / "binding.json"
    need(binding() == fetch(index) and sha(index) == lock["binding"], "changed code or model")
    inventory = {}
    for k in DEV + HOLD:
        items = examples(k)
        p = DIR / f"v{k}.json"
        if k in DEV:
            need(sha(p) == lock["records"][str(k)], "development outputs")
        results = fetch(p)
        rows = score(k, items, results)
        for item in items:
            key = item["key"]
            gold = normalize(item["ref"], item["lang"])
            for name, heard in results[key].items():
                c = rows[key][name]
                need(c["match"] + c["wrong"] + c["missing"] == c["numbers"], "numeric coverage")
                text = normalize(heard, item["lang"])
                c.update(path_match=int(bool(numbers(gold)) and path(text) == path(gold)),
                         output=len(text.split()))
        inventory[k] = [(item, rows[item["key"]]) for item in items]
    return inventory, lock["selected"]


def summarize(inventory, candidates):
    dev = [pair for k in DEV for pair in inventory[k]]
    hold = [pair for k in HOLD for pair in inventory[k]]
    refs = {(t["lang"],normalize(t["ref"], t["lang"])) for t, _ in dev}
    files = {t["digest"] for t, _ in dev}
    need(not {t["digest"] for t, _ in hold} & files, "shared audio")
    duplicate_refs = [
        t["key"] for t,_ in hold if (t["lang"],normalize(t["ref"], t["lang"])) in refs
    ]
    groups = dict(dev=dev, control=hold)
    groups.update({f"v{k}": v for k,v in inventory.items()})
    view, delta, voices = {}, {}, {}
    for name,pairs in groups.items():
        view[name] = {}
        for lang in LANG:
            local = [(item, row) for item, row in pairs if item["lang"] == lang]
            if name == "dev":
                need(candidates[lang] == choose([row for _,row in local]), "selection")
            if name == "control":
                delta[lang] = {key: paired(local, key) for key in set(candidates[lang].values())}
            if name.startswith("v"):
                names = {item["voice"] for item, _ in local}
                need(len(names) == 1, "mixed voice")
                voices.setdefault(name, {})[lang] = names.pop()
            view[name][lang] = totals([row for _,row in local])
    return dict(metrics=view, paired_control=delta, dev_control_text_overlap=duplicate_refs,
                selected=candidates, voices=voices,
                hashes={n:sha(DIR/n) for n in ("binding.json","selection.json","report.py",
                    *(f"v{k}.json" for k in DEV+HOLD))})


def render(data):
    results = data["metrics"]
    choice = data["selected"]
    lines = ["# CTC на старых синтетических голосах eSpeak NG", "",
        "Проверяются только расшифровки GigaAM Multilingual CTC INT8 до прикладных фильтров. "
        "Использованы 200 сохранённых WAV, по 25 на каждый из восьми голосов. Один и тот же сигнал служит входом всех вариантов. "
        "Базовая версия соответствует жадному декодированию из experiments/giga-026/giga.py.",
        "", "| Серия | Назначение | RU | KK |", "|---|---|---|---|",
    ]
    for k in DEV+HOLD:
        voices = data["voices"][f"v{k}"]
        phase = "подбор" if k in DEV else "контроль"
        lines.append(f"| v{k} | {phase} | {voices['ru']} | {voices['kk']} |")
    lines += [
        "", "Отбор выполняется отдельно для языков на v5 и v6, затем фиксируется в selection.json до декодирования v4 и v7. "
        "При подсчёте учитывается язык входной реплики, в том числе после переключения. "
        f"Совпадений файлов WAV по SHA-256 между частями нет. Повторяющихся в контроле нормализованных реплик из подбора — {len(data['dev_control_text_overlap'])}. "
        "Все четыре серии старые, годятся для сравнения методов на этой выборке. Независимая приёмка требует других данных.",
        "", "К суффиксу b относится величина вычитания из оценки blank в каждом кадре CTC перед argmax. "
        "base сохраняет сигнал без изменений. white-46 добавляет белый шум с СКО −46 дБ относительно полной шкалы перед извлечением признаков. "
        "vtln-090 преобразует частоты в лог-мел-матрице по формуле f′ = 0,90 f / (1 − 0,10 f), где f выражена в долях частоты Найквиста. "
        "speed-090 проигрывает сигнал со скоростью 0,90 с линейной интерполяцией, одновременно меняя высоту и длительность.",
        "", "WER — сумма расстояний Левенштейна между словами после engine.normalize, делённая на число слов эталона. "
        "«Целиком» означает точное совпадение нормализованной фразы. Для чисел важны все значения, порядок и дефисы. "
        "Подмена — любое расхождение непустой последовательности с эталоном, включая неполную последовательность. "
        "Пропуск — отсутствие всех ожидаемых чисел. Вставка — появление числа там, где эталон не содержит ни одного. "
        "Учитываются и порядковые числительные, и числовые формы в составе фраз. Это диагностика по нормализации приложения.",
        "", "best_wer минимизирует WER. guarded дополнительно исключает варианты с потерей хотя бы одной верной последовательности чисел или новой подменой либо вставкой на подборе. "
        "При равенстве предпочтение по очереди получают большее число правильных числовых ответов, меньше ошибок с непустым значением, больше точных фраз и более ранний вариант из run.py. "
        "Ограничение применяется только при выборе настройки на уровне языка. Решение для отдельной записи от её эталона не зависит.",
    ]
    lines.extend(heading("Контроль на v4 и v7, по 50 записей на язык"))
    for lang in LANG:
        for kind in ("greedy","best_wer","guarded"):
            mode = choice[lang][kind]
            lines.append(metric(lang, f"{kind} · {mode}", results['control'][lang][mode]))
    lines += ["", "### Изменение относительно базового варианта", ""]
    for lang in LANG:
        for mode in dict.fromkeys([choice[lang]["best_wer"],choice[lang]["guarded"]]):
            d = data['paired_control'][lang][mode]
            table = results['control'][lang]
            low, high = d['ci95_pp']
            diff = 100*(table[mode]['wer'] - table[BASE]['wer'])
            lines.append(
                f"- {lang.upper()} {mode} изменил WER на {diff:+.2f} п.п. (95% интервал от {low:+.2f} до {high:+.2f}). "
                f"Реплик с меньшим числом ошибок {len(d['wer_better'])}, с большим {len(d['wer_worse'])}. "
                f"Верных числовых последовательностей получено дополнительно {len(d['numbers_won'])}, потеряно {len(d['numbers_lost'])}. "
                f"Новых подмен {len(d['new_wrong_numbers'])}, новых вставок {len(d['new_intrusions'])}. "
                f"С дополнительным требованием сохранить роли статьи и пункта в тексте совпало {table[mode]['path_match']}/{table[mode]['numbers']}."
            )
    lines += ["", "Интервалы получены парным бутстрэпом по сценариям внутри каждого контрольного голоса с сохранением связанных реплик. "
              "Выполнено 4096 повторов с PCG64(20261217). Интервалы описывают вариативность фраз при двух заданных голосах на язык. Перенос на других дикторов они не оценивают."]
    for k in HOLD:
        lines.extend(heading(f"Контроль v{k}, по 25 записей на язык"))
        for lang in LANG:
            for name in dict.fromkeys([choice[lang][key] for key in ("greedy","best_wer","guarded")]):
                lines.append(metric(lang,name,results[f'v{k}'][lang][name]))
    lines.extend(heading("Подбор v5 и v6, все 20 вариантов"))
    for lang in LANG:
        for name in MODENAMES:
            lines.append(metric(lang,name,results['dev'][lang][name]))
    return '\n'.join(lines)+'\n'


def main():
    data = summarize(*collect())
    text = render(data)
    if "--verify" in sys.argv:
        need(data == fetch(DIR/"metrics.json"), "metrics changed")
        need(text == (DIR/"tables.md").read_text("utf8"), "tables changed")
    else:
        dump(DIR/"metrics.json",data)
        (DIR/"tables.md").write_text(text,'utf8')
    print("OK", data['selected'])


if __name__ == "__main__":
    main()
