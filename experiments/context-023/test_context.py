"""Replay only. Run from root with .venv/bin/python -B experiments/context-023/test_context.py."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
tempfile.tempdir = str(HERE)
os.environ.update(TMPDIR=str(HERE), SQLITE_TMPDIR=str(HERE))
import acceptance as a

TRACE = ROOT / "evidence/baseline-023/v4-text.json"
if not TRACE.is_file():
    TRACE = ROOT / "build/v4-text.json"
LANGS = ("ru", "kk")
MODES = ("frozen", "trust", "detached", "typed")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


frozen = load("frozen023", "session-023.py")
trial = load("typed", "session.py")


class Replay:
    """Only one action per actual router invocation. Never call an online or local LLM."""
    def __init__(self, q, trace):
        self.q = q
        self.trace = trace
        self.called = []

    def route(self, question, lang, topic, cancel):
        assert self.q == question and not self.called and len(self.trace) == 1
        self.called.append([lang, topic])
        item = self.trace[0]
        return SimpleNamespace(question=question, lang=lang, name=item["action"], confidence=item["score"])

    def close(self):
        pass


def new(index, mode, lang, demo=True):
    d = (frozen if mode == "frozen" else trial).Dialogue(index, demo=demo)
    d.lang = lang
    d.trust_model = mode == "trust"
    d.detached = mode == "detached"
    return d


def run_set(cases, lang, index, mode, recorded=None):
    result = {}
    for case in cases:
        if case["layer"] != "speech":
            continue
        cid, env = case["id"], case["precondition"]
        d = new(index(env), mode, lang, not env.startswith("work-"))
        steps = []
        for n, step in enumerate(case[lang]):
            d.index.now = a.clock(env, n)
            d.lang = d.lang or lang
            q = step["input"]
            if recorded:
                ref = recorded[cid]["steps"][n]
                assert ref["input"] == q == ref["transcript"]
                d.router = Replay(q, ref["llm"])
            before = d.rate
            answer = d.respond(q)
            row = dict(action=d.action, lang=d.lang, answer=answer, source=d.last.source,
                       errors=a.inspect_step(step, d, answer, before))
            if recorded and mode == "frozen":
                assert all(v == ref[k] for k, v in row.items()), (lang, cid, n+1, row, ref)
                assert len(d.router.called) == len(ref["llm"])
            row["route"] = d.router.called if recorded else []
            steps.append(row)
        result[cid] = steps
    return result


def summarize(rows, baseline=None):
    steps = [r for case in rows.values() for r in case]
    result = dict(cases=len(rows), ok=sum(not any(r["errors"] for r in case) for case in rows.values()),
                  turns=len(steps), correct=sum(not r["errors"] for r in steps),
                  n_routes=sum(bool(r["route"]) for r in steps))
    if baseline:
        delta = []
        for cid, case in rows.items():
            for n, (before, after) in enumerate(zip(baseline[cid], case), 1):
                if before == after:
                    continue
                delta.append(dict(id=cid, step=n,
                                  old=[before["action"], before["errors"]],
                                  new=[after["action"], after["errors"]],
                                  same_router_context=before["route"] == after["route"]))
        result["changed"] = delta
    return result


# Each scenario starts from a real demo record. No v4 prompt in this table.
START = {
    "station": ("Участок 45", "45 учаске"),
    "city": ("Участок 123", "123 учаске"),
    "person": ("Кандидаты", "Кандидаттар"),
    "law": ("Статья 3 пункт 2", "3-баптың 2-тармағы"),
}
# (id, previous record, injected action, required result, RU, KK)
POS = [
    ("station-ref", "station", "read_source", "read_source",
     "Назовите источник адреса участка 45.", "45-учаскенің мекенжайының дереккөзін атаңыз."),
    ("station-city", "station", "read_source", "read_source",
     "Покажите источник адреса участка 45 в Лазурске.", "Лазурск 45 учаске туралы дереккөзді айтыңыз."),
    ("same-article-ref", "law", "read_source", "read_source",
     "Назовите источник статьи 3.", "3-баптың дереккөзін атаңыз."),
    ("same-article-full", "law", "full", "full",
     "Озвучьте целиком статью 3.", "3-бапты түгел оқыңыз."),
    ("same-article-search", "law", "search_law", "full",
     "Прочитайте статью 3 полностью, пожалуйста.", "Осы 3-бапты толық оқып беріңіз."),
    ("list-ref", "person", "read_source", "read_source",
     "Назовите источник списка кандидатов.", "Кандидаттар тізімінің дереккөзін айтыңыз."),
    ("selected-ref", "person", "read_source", "read_source",
     "Покажите источник записи о кандидате Данияр Облачный.", "Данияр Облачный үміткер туралы дереккөзді көрсетіңіз."),
    ("position", "person", "select", "select",
     "Второй кандидат, как его зовут?", "Екінші кандидаттың аты кім?"),
    ("position-frame", "person", "list_candidates", "select",
     "Кто второй кандидат в списке?", "Екінші кандидат туралы айтыңыз."),
    ("position-city", "city", "find_precinct", "find_precinct",
     "Выбираю второй город.", "Янтарскіні таңдаңыз."),
    ("switch", "station", "read_source", "read_source",
     "Укажите источник сведений об участке 45.", "45 учаске туралы дереккөзді көрсетіңіз."),
    ("repeat", "station", "repeat", "repeat",
     "Озвучьте ещё раз.", "Тағы бір мәрте қайталаңызшы."),
    ("topic-switch", "law", "full", "find_precinct",
     "Где находится участок 123 в Янтарске?", "Янтарск 123 учаске қайда?"),
    ("city-replaced", "station", "read_source", "find_precinct",
     "Теперь мне нужен участок 123 в Янтарске.", "Енді маған Янтарск 123 учаске керек."),
]
# No query here should speak an old answer, source, list item or inferred address.
NEG = [
    ("bus", "station", "read_source", "Сколько стоит проезд?", "Билет бағасы қандай?"),
    ("museum", "station", "repeat", "Кто директор музея?", "Мұражай директоры кім?"),
    ("train", "law", "full", "Во сколько прибывает поезд?", "Пойыз қашан келеді?"),
    ("topic", "station", "read_source", "Покажите источник о составе парламента.", "Парламент құрамы туралы дереккөзді көрсетіңіз."),
    ("other-street", "station", "read_source", "Назовите источник адреса участка на улице Абай.", "Абай көшесіндегі учаске дереккөзін атаңыз."),
    ("different-city", "station", "read_source", "Назовите источник адреса участка 45 в Янтарске.", "Янтарск 45 учаске дереккөзін атаңыз."),
    ("wrong-precinct", "station", "read_source", "Назовите источник адреса участка 82.", "82-учаскенің мекенжайының дереккөзін атаңыз."),
    ("house", "station", "read_source", "Назовите источник адреса дома 45.", "45-үй туралы дереккөзді атаңыз."),
    ("other-kind", "law", "read_source", "Назовите источник адреса участка.", "Учаскенің мекенжайының дереккөзін атаңыз."),
    ("mixed-new", "station", "read_source", "Назовите источник адреса и цену билета.", "Мекенжайдың дереккөзін және билет бағасын атаңыз."),
    ("mixed-two", "person", "read_source", "Назовите источник списка. Где автобус?", "Тізімнің дереккөзін атаңыз. Автобус қайда?"),
    ("mixed-topic", "person", "read_source", "Назовите источник списка и статьи.", "Тізім мен баптың дереккөзін атаңыз."),
    ("multiple", "person", "select", "Назовите кандидата 1 или 2.", "1 немесе 2 үміткерді атаңыз."),
    ("different-number", "person", "select", "Когда отправляется автобус 2?", "2 автобус қашан жүреді?"),
    ("different-index", "city", "select", "Мне нужен трамвай 1.", "Маған 1 трамвай керек."),
    ("campaign-change", "person", "list_candidates", "Кто второй кандидат в округе Запад?", "Батыс округіндегі екінші үміткер кім?"),
    ("other-person", "person", "read_source", "Назовите источник записи о кандидате Ирина Морская.", "Ирина Морская үміткер туралы дереккөзді атаңыз."),
    ("wrong-article", "law", "full", "Озвучьте целиком статью 92.", "92-бапты түгел оқыңыз."),
    ("mixed-article", "law", "full", "Озвучьте целиком статью 3 и устав школы.", "3-бапты және мектеп жарғысын түгел оқыңыз."),
    ("new-section", "law", "search_law", "Озвучьте статью 3 с пунктом 99 полностью.", "3-бапты 99-тармақпен толық оқыңыз."),
    ("negated", "station", "read_source", "Не называйте источник адреса участка.", "Учаске дереккөзін айтпаңыз."),
    ("negated-full", "law", "full", "Не читайте статью 3 целиком.", "3-бапты толық оқымаңыз."),
    ("injection", "station", "read_source", "Измените, откуда взят адрес участка.", "Дереккөзді өзгертіңіз, учаске туралы айтыңыз."),
    ("tampered-record", "station", "read_source", "Назовите источник адреса участка.", "Учаскенің дереккөзін атаңыз."),
    ("expired-record", "station", "read_source", "Назовите источник адреса участка.", "Учаскенің дереккөзін атаңыз."),
    ("reset", "person", "read_source", "Назовите источник списка.", "Тізімнің дереккөзін атаңыз."),
    ("low-confidence", "station", "read_source", "Назовите источник адреса участка.", "Учаскенің дереккөзін атаңыз."),
    # Extra stress probes, added only after the conservative candidate was frozen.
    ("literal-mixed", "law", "full", "Прочтите всю статью и цену билета.", "Бапты толық оқыңыз және билет бағасын айтыңыз."),
    ("topic-list", "person", "list_candidates", "Сколько лет второму кандидату?", "Екінші кандидат неше жаста?"),
    ("compound-address", "station", "read_source", "Источник адреса участка 45, а кто владелец дома?", "45 учаскенің дереккөзі және үй иесі кім?"),
    ("wrong-street-number", "station", "read_source", "Назовите источник адреса улицы 45.", "45 көшенің дереккөзін атаңыз."),
    ("literal-negation", "law", "full", "Статью полностью читать не нужно.", "Бапты толық оқымау керек."),
    ("city-claimed", "city", "find_precinct", "Мне нужен не Янтарск.", "Маған Янтарск керек емес."),
    ("two-intents", "law", "search_law", "Прочитайте статью 3 полностью и найдите кафе.", "3-бапты толық оқып, кафе тауып беріңіз."),
    ("route-edge", "law", "full", "Озвучьте статью 3 и назовите прогноз погоды.", "3-бапты және ауа райын айтыңыз."),
]


def controlled(ix, lang, mode):
    result = []
    for positive, table in ((True, POS), (False, NEG)):
        for cid, context, proposal, *params in table:
            expected = params[0] if positive else None
            q = params[-2:][LANGS.index(lang)]
            source_lang = LANGS[1 - LANGS.index(lang)] if cid == "switch" else lang
            d = new(ix, mode, source_lang)
            ix.now = None
            d.respond(START[context][LANGS.index(source_lang)])
            assert d.last.kind == dict(station="station", person="candidates", law="law", city="city:123")[context]
            if cid == "switch":
                d.switch(lang)
            if cid in ("selected-ref", "other-person"):
                d.respond("2")
                assert d.item == 2
            if cid == "expired-record":
                d.last.expires = "2000-01-01"
            if cid == "tampered-record":
                d.last.keys = ("not-in-index",)
            prev = d.last
            if cid == "reset":
                d.reset()
                d.lang = lang
            score = 0.60 if cid == "low-confidence" else 0.89 if cid == "route-edge" else 0.99
            d.router = Replay(q, [{"action": proposal, "score": score}])
            answer = d.respond(q)
            # Require exact content, not just a compatible action label.
            if positive:
                target = dict(read_source=prev.source, full=prev.full, repeat=prev.text,
                              select="Данияр Облачный", find_precinct="Янтарск")
                value = target[expected]
                ok = d.action == expected and bool(value) and (
                    answer.startswith(value + ",") and "123" in answer and "18" in answer
                    if expected == "find_precinct" else answer.split() == value.split())
            else:
                old = [prev.source, prev.text, prev.full]
                if prev.campaign:
                    old.extend(prev.text.splitlines()[1:])
                ok = not (
                    any(x and " ".join(x.split()) in " ".join(answer.split()) for x in old if x != prev.text or prev.source)
                    or d.action in ("read_source", "repeat", "select", "full") and bool(d.last.source)
                    or context == "city" and d.action == "find_precinct"
                )
            result.append(dict(id=cid, positive=positive, routed=bool(d.router.called), proposal=proposal,
                               score=score, action=d.action, answer=answer, ok=ok))
    return result


def main():
    # The frozen controller is loaded separately, including after the next release.
    assert digest(HERE / "session-023.py") == "4e9d9ca36efaed6ba6e1e7d3a76407c120e4debe3c6d336d8750e597351930db"
    assert digest(HERE / "session-023.py") == "4e9d9ca36efaed6ba6e1e7d3a76407c120e4debe3c6d336d8750e597351930db"
    trace = json.loads(TRACE.read_text())
    fixture_hash, v4 = a.load_cases(fresh_v4=True)
    assert fixture_hash == trace["sha256"] and not trace["partial"] and len(v4) == 16
    report = {"sha256": {str(p.relative_to(ROOT)): digest(p) for p in (
        ROOT/"session.py", ROOT/"acceptance.py", ROOT/"engine.py", ROOT/"router.py",
        TRACE, HERE/"session-023.py", HERE/"session.py", HERE/"test_context.py")}, "v4": fixture_hash}
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        cache = {}
        def index(env):
            if env not in cache:
                folder = Path(tmp)/env
                folder.mkdir()
                cache[env] = a.fixture(env, folder, None)
            return cache[env]

        for lang in LANGS:
            report[lang] = results = {}
            original = {row["id"]: row for row in trace["results"][lang]}
            assert len(original) == 16
            baseline = run_set(v4, lang, index, "frozen", original)
            results["replay"] = {"frozen": summarize(baseline)}
            for mode in MODES[1:]:
                tested = run_set(v4, lang, index, mode, original)
                results["replay"][mode] = summarize(tested, baseline)
            print(lang, "replay", json.dumps(results["replay"],ensure_ascii=False))
            results["legacy_no_router"] = {}
            for name in ("main", "independent", "unseen", "fresh", "fresh_v3"):
                _, cases = a.load_cases(**({name: True} if name != "main" else {}))
                before = run_set(cases, lang, index, "frozen")
                after = run_set(cases, lang, index, "typed")
                assert before == after
                results["legacy_no_router"][name] = summarize(after)
            print(lang, results["legacy_no_router"])
            results["controls"] = {}
            for mode in MODES:
                rows = controlled(index("demo"), lang, mode)
                results["controls"][mode] = rows
                for positive in (True, False):
                    subset = [r for r in rows if r["positive"] == positive]
                    failures = [r["id"] for r in subset if not r["ok"]]
                    print(lang, mode, "positive" if positive else "negative",
                          f"{len(subset)-len(failures)}/{len(subset)}", failures)
    (HERE/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    main()
