"""Is source retrieval by question similarity safe without intent checks?
This is a post-run diagnostic. No reference queries are installed in the product.
"""
import hashlib
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
sys.path.insert(0, str(ROOT))
from acceptance import load_cases
from engine import Encoder
import numpy as np

def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()

def direct(cases, lang):
    for case in cases:
        if case["layer"] == "speech" and case["precondition"] == "demo":
            first = case[lang][0]
            if first["sources"]:
                yield (case["id"], first["input"], set(first["sources"]))

def evaluate(encoder, tests, probes, control, lang):
    refs = list(direct(tests,lang))
    seen = list(direct(probes,lang))
    assert len(seen)==10 and len(refs)==46
    observations=seen+[(row['id'],row[lang],set()) for row in control]
    assert len(observations)==28
    assert not {t for _,t,_ in observations}.intersection(t for _,t,_ in refs)
    embed=encoder.run([q for _,q,_ in refs+observations])
    a,b=embed[:len(refs)],embed[len(refs):]
    assert np.allclose(np.linalg.norm(embed, axis=1),1,atol=1e-5)
    records=[]
    for (index,q,targets),scores in zip(observations,b@a.T,strict=True):
        nearest=int(np.argmax(scores))
        match,_,sources=refs[nearest]
        records.append(dict(id=index, positive=bool(targets), nearest=match,
                            score=round(float(scores[nearest]),6),
                            any_source_overlap=bool(sources&targets)))
    rows=[]
    for threshold in [0,.6,.7,.8,.9,.95]:
        selected=[x for x in records if x['score']>=threshold]
        rows.append(dict(cutoff=threshold,
                         source_hit=sum(x['any_source_overlap'] for x in selected),
                         other_source=sum(x['positive'] and not x['any_source_overlap'] for x in selected),
                         on_negative=sum(not x['positive'] for x in selected)))
    upper=max(x['score'] for x in records if not x['positive'] or not x['any_source_overlap'])
    return dict(rows=records, curve=rows, unsafe_max=upper,
                upper_bound_above_all_errors=sum(x['score']>upper for x in records))

def main():
    source=BASE/'negatives.json'
    negatives=json.loads(source.read_bytes())
    assert len(negatives)==len({x['id'] for x in negatives})==18
    first,regular=load_cases()
    second,new=load_cases(fresh_v9=True)
    encoder=Encoder(ROOT/'models/semantic')
    out={'v1':first,'v9':second,'controls':digest(source),'encoder':encoder.id,
         'program':digest(Path(__file__))}
    for lang in ('ru','kk'):
        result=out[lang]=evaluate(encoder,regular,new,negatives,lang)
        print(lang,result['curve'],result['upper_bound_above_all_errors'])
    serialized=json.dumps(out,indent=2,ensure_ascii=False)+'\n'
    if '--verify' in sys.argv:
        assert (BASE/'result.json').read_text()==serialized
    else:
        (BASE/'result.json').write_text(serialized)

if __name__ == '__main__':
    main()
