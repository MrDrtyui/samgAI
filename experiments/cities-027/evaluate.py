"""Offline scorer only. Ground truth is never supplied to the detector."""
from prepare import BASE,ROOT,MODEL,LANGS,CACHE,req,sha,save,giga,plan
import csv, json
from pathlib import Path
import numpy as np
import city_ctc
from collections import Counter
from dataclasses import asdict

GROUPS = dict(main_city=13, main_no_city=121, known=12, near=36, other=24, ambiguous=8)
METHODS = ("free", "liberal", "guarded", "strict")


def lexicon():
    maps=[]
    for file in ('stations.csv','stations.kk.csv'):
        with (ROOT/'demo'/file).open(encoding="utf8") as f:
            rows=list(csv.DictReader(f,delimiter=';'))
            entries={r["key"]:r["city"].strip() for r in rows}
            req(len(entries)==len(rows),'duplicate key')
            maps.append(entries)
    req(maps[0]==maps[1], 'the demo requires a verified bilingual name mapping')
    return set(maps[0].values())


def outcome(row,key):
    gold=row["expected"]
    actual=row["guess"][key]
    if gold is None:
        return "false" if actual else "rejected"
    if actual is None:
        return "abstain"
    return "correct" if gold==actual else "wrong_city"


def count(rows):
    totals={}
    for method in METHODS:
        c=Counter(outcome(r,method) for r in rows)
        d={name:c[name] for name in ('correct','wrong_city','abstain','false','rejected')}
        req(sum(d.values())==len(rows),'count')
        d["recovered"]=sum(outcome(r,method)=="correct" and outcome(r,"free")!="correct" for r in rows)
        d["lost"]=sum(outcome(r,method)!="correct" and outcome(r,"free")=="correct" for r in rows)
        d["n"]=len(rows)
        totals[method]=d
    return totals


def evaluate():
    manifest=json.loads((BASE/'manifest.json').read_bytes())
    outputs=json.loads((BASE/'outputs.json').read_bytes())
    req(outputs['manifest']==sha(BASE/'manifest.json'),'input binding')
    req(manifest['rows']==plan() and manifest['n']==len(outputs['rows'])==428,'complete')
    for file,value in manifest['sha256'].items():
        req(sha(ROOT/file)==value,'changed files')
    labels=giga._tokens(MODEL/'tokens.txt')
    decoder=city_ctc.Gazetteer(lexicon(),labels)
    results=[]
    for i,(item,stored) in enumerate(zip(manifest['rows'],outputs['rows'],strict=True)):
        path=CACHE/f"{i:03d}.npy"
        req(stored['id']==item['id'] and stored['scores']==sha(path),'output correspondence')
        logits=np.load(path,allow_pickle=False)
        words,scores=decoder.evidence(logits)
        req(' '.join(words)==stored['text'],'word segmentation')
        exact=[decoder.forms[w] for w in words if w in decoder.forms]
        guess={"free":exact[0] if len(exact)==1 else None,**city_ctc.decide(words,scores)}
        req(set(guess)==set(METHODS), 'methods')
        results.append(dict(id=item['id'],lang=item['lang'],group=item['group'],expected=item['expected'],
                            text=item['text'],free=stored['text'],guess=guess,
                            best=[asdict(s) for s in scores[:3]]))
    stats={}
    for group,n in GROUPS.items():
        stats[group]={}
        for lang in LANGS:
            subset=[r for r in results if r['group']==group and r['lang']==lang]
            req(len(subset)==n,'coverage')
            stats[group][lang]=count(subset)
    bindings={str(f.relative_to(BASE)):sha(f) for f in (BASE/'manifest.json',BASE/'outputs.json',
              Path(city_ctc.__file__),Path(__file__),BASE/'check.py')}
    save(BASE/'results.json',dict(bindings=bindings,n=len(results),complete=True,stats=stats,rows=results))
    print(json.dumps({group:count([r for r in results if r["group"]==group]) for group in GROUPS},indent=1))
    print(sha(BASE/'results.json'))


if __name__=="__main__":
    evaluate()
