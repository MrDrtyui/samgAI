"""Measure the effect attainable by changing only the legal output of Router.route.

No inference by Qwen. Synthetic diagnostic inputs only. A failing prefix never
becomes a passing scenario, so no children of a failed prefix need enumeration.
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
sys.path.insert(0, str(ROOT))
import acceptance as score
import engine
from router import TOOLS, Action
from session import Dialogue


class TestRouter:
    def __init__(self):
        self.trace = []

    def route(self, question, lang, topic, cancel):
        if self.trace:
            raise AssertionError("one turn must request at most one route")
        self.trace.append(self.choice)
        return Action(self.choice or "refuse", float(bool(self.choice)), question, lang)


class MemoEncoder(engine.Encoder):
    def __init__(self):
        super().__init__(ROOT / 'models/semantic')
        self.cache = {}

    def run(self, texts):
        key = tuple(texts)
        if key not in self.cache:
            self.cache[key] = super().run(key)
        return self.cache[key].copy()


def simulate(index, case, language, choices):
    env = case['precondition']
    router = TestRouter()
    d = Dialogue(index, demo=not env.startswith("work-"), router=router)
    d.lang = language
    log = []
    for i, choice in enumerate(choices):
        step = case[language][i]
        if not d.lang:
            d.lang = language
        index.now = score.clock(env, i)
        router.choice = choice
        router.trace.clear()
        previous = d.rate
        answer = d.respond(step['input'])
        log.append(dict(
            action=d.action, lang=d.lang, source=d.source, answer=answer,
            errors=score.inspect_step(step, d, answer, previous),
            called=bool(router.trace),
        ))
    return log


def audit(index, case, lang, recorded):
    assert recorded['id'] == case['id']
    steps = recorded['steps']
    assert len(steps) == len(case[lang])
    actual = []
    for step in steps:
        trace = step['llm']
        assert len(trace) <= 1
        actual.append(trace[0]['action'] if trace and trace[0]['score'] >= 0.65 else '')
    replay = simulate(index, case, lang, actual)
    for left, right in zip(steps, replay, strict=True):
        assert bool(left['llm']) == right.pop('called')
        for key, value in right.items():
            if left[key] != value:
                raise AssertionError((case['id'], lang, key, left[key], value))
    # Every branch is a real possible proposal including a below-threshold result.
    results = []
    prefixes = [()]
    options = ('', *TOOLS.values())
    for _ in steps:
        if not prefixes:
            break
        attempts, surviving, outcomes = 0, [], set()
        for prefix in prefixes:
            for next_choice in options:
                path = prefix + (next_choice,)
                end = simulate(index, case, lang, path)[-1]
                attempts += 1
                outcomes.add(end['action'])
                if not end['errors']:
                    surviving.append(path)
                if not end['called']:
                    # The current proposal has no effect without a router call.
                    break
        results.append(dict(tested=attempts, viable=len(surviving), actions=sorted(outcomes)))
        prefixes = surviving
    success = bool(prefixes)
    measured = recorded['status'] == 'PASS'
    assert not measured or success
    return dict(
        id=case['id'], measured=measured, reachable=success, depths=results,
        witness=prefixes[0] if success and not measured else None,
    )


def main():
    protocol = ROOT/'evidence/v9-text.json'
    observations = json.loads(protocol.read_bytes())
    digest, cases = score.load_cases(fresh_v9=True)
    assert digest == observations['sha256'] and observations['level'] == 'text'
    assert not observations['partial'] and observations['llm']
    assert len(set(TOOLS.values())) == len(TOOLS) == 9
    enc = MemoEncoder()
    measurements = {}
    summaries = {}
    snapshots = {}
    for lang in ('ru', 'kk'):
        rows = measurements[lang] = []
        for case, row in zip(cases, observations['results'][lang], strict=True):
            with tempfile.TemporaryDirectory() as tmp:
                ix = score.fixture(case['precondition'], Path(tmp), enc, snapshots)
                rows.append(audit(ix, case, lang, row))
        summaries[lang] = dict(
            n=len(rows), measured=sum(x['measured'] for x in rows),
            possible=sum(x['reachable'] for x in rows),
            unrecoverable_at_first_turn=sum(not x['depths'][0]['viable'] for x in rows),
            prefixes=sum(step['tested'] for row in rows for step in row['depths']),
        )
        print(lang, summaries[lang], flush=True)
    paths = [ROOT/file for file in ('engine.py','session.py','router.py','materials.py','acceptance.py')]
    paths.extend((Path(__file__).resolve(),protocol))
    result = dict(
        suite=digest, proposal_choices=list(TOOLS.values()), encoder=enc.id,
        files={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        summary=summaries, rows=measurements,
    )
    data = json.dumps(result, ensure_ascii=False, indent=2)+'\n'
    if '--verify' in sys.argv:
        assert (BASE/'result.json').read_text() == data
    else:
        (BASE/'result.json').write_text(data)


if __name__ == '__main__':
    main()
