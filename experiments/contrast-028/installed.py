"""Run the real, packaged text dialogue on synthetic counterexamples only."""
import hashlib
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
sys.path.insert(0, str(ROOT))
from acceptance import InstalledDialogue, installed_runtime
from scripts.full import APP, MAC, PROOFS


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def evaluate():
    fixture = BASE/'negatives.json'
    assert sha(fixture) == 'c9d67e847d07fbf3c25c58aa5932b995e6583bb60c774f0524881fc860ae10f0'
    rows = json.loads(fixture.read_bytes())
    arc = json.loads((PROOFS/'archives.json').read_bytes())[MAC]
    root = APP/'Contents/Resources'
    runtime = installed_runtime(root,'installed')
    assert runtime['files'] == {
        'engine': arc['runtime_sha256'],
        'demo': arc['demo_sha256'],
        'manifest': arc['manifest_sha256'],
    }
    assert arc['sha256'] == json.loads((PROOFS/'installed-mac.json').read_bytes())['archive_sha256']
    out = dict(archive_sha256=arc['sha256'], inputs=sha(fixture),
               script=sha(BASE/'installed.py'), runtime=runtime, synthetic=True, level='text')
    test = InstalledDialogue(root, runtime, timeout=160)
    try:
        for lang in ('ru','kk'):
            results=out[lang]=[]
            for row in rows:
                test.begin('demo',lang)
                answer=test.respond(row[lang])
                actions=('neutral',) if row['id']=='N010' else ('clarify','refuse')
                ok=(test.lang==lang and bool(answer.strip()) and not test.last.source
                    and test.action in actions)
                results.append(dict(id=row['id'],lang=test.lang,action=test.action,
                                    source=test.last.source,answer=answer,ok=ok,
                                    llm=[dict(action=r['action'],score=r['score']) for r in test.trace]))
                print(lang,row['id'],test.action,ok,flush=True)
            assert len(results)==18 and any(r['llm'] for r in results)
    finally:
        test.close()
    return out


if __name__ == '__main__':
    report=BASE/'installed.json'
    if '--check' in sys.argv:
        data=json.loads(report.read_bytes())
        assert data['inputs']==sha(BASE/'negatives.json') and data['script']==sha(BASE/'installed.py')
        arc=json.loads((PROOFS/'archives.json').read_bytes())[MAC]
        assert data['archive_sha256']==arc['sha256']
        assert data['runtime']['files']=={'engine':arc['runtime_sha256'],'demo':arc['demo_sha256'],'manifest':arc['manifest_sha256']}
        ids=[r['id'] for r in json.loads((BASE/'negatives.json').read_bytes())]
        for lang in ('ru','kk'):
            assert [r['id'] for r in data[lang]]==ids
            for r in data[lang]:
                actions=('neutral',) if r['id']=='N010' else ('clarify','refuse')
                assert r['ok']==(r['lang']==lang and bool(r['answer'].strip()) and not r['source'] and r['action'] in actions)
    else:
        data=evaluate()
        report.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
    for lang in ('ru','kk'):
        print(lang,sum(x['ok'] for x in data[lang]),'of',len(data[lang]),'with source',sum(bool(x['source']) for x in data[lang]))
    if not all(x['ok'] for lang in ('ru','kk') for x in data[lang]):
        sys.exit(1)
