"""Local single-thread synthetic CTC trial. Only old v4..v7 inputs, no dialogue or training."""
from pathlib import Path
import os,sys
sys.dont_write_bytecode=True
for key in ["OMP_NUM_THREADS","MKL_NUM_THREADS","VECLIB_MAXIMUM_THREADS","OPENBLAS_NUM_THREADS","NUMEXPR_NUM_THREADS"]:
    os.environ[key]="1"
DIR=Path(__file__).resolve().parent
ROOT=DIR.parents[1]
sys.path[:0]=[str(ROOT/"experiments/giga-026"),str(ROOT)]
import giga
import numpy as np
import re,json,hashlib,time,wave,platform,resource,importlib.metadata
from collections import Counter
from engine import normalize
from speech import load_wav

DEV=(5,6)
HOLD=(4,7)
LOCK={
 4:"a8008889d40346384a3bc6f9e72aa95a2cdf3b9b0cf119c16f3079e61645e4ee",
 5:"bcc8d669853b8db4d55d43eb032ad28c4d49b358e84dde55d4cbad9cf8486b32",
 6:"1a59ed50378f7f423a619443580a3dcaaef0107d5247281d51c54a1db25ffd2c",
 7:"2f36cd74c21899d9627295fb1931f08234114e939b810cab4a6ad752841ef614"}
PENALTIES=(0.,1.,2.,4.,6.)
# Fixed prior to measuring scores. Each named feature variant requires one new forward pass.
MODES=("base","pink-48","white-66","white-46","white-32","vtln-090","vtln-110","speed-090","speed-110")
LANG=("ru","kk")
ENGINE="c757995d6a3e888b64878df7a31cfd51d7d8626bfa5b1fc5389b8ca98344de2e"
MODELS=ROOT/"build/giga-026/models"
if not (MODELS/"model.int8.onnx").is_file(): MODELS=ROOT/"models/giga"
def need(cond,msg):
    if not cond: raise ValueError(msg)

def sha(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def dump(p,data):
    q=p.with_suffix('.part')
    q.write_text(json.dumps(data,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n','utf8')
    q.replace(p)

def fetch(p):
    return json.loads(p.read_bytes())

def fingerprint(p,first,last):
    code=(ROOT/p).read_text('utf8')
    i=code.index(first)
    j=code.index(last,i)
    return hashlib.sha256(code[i:j].encode()).hexdigest()

def examples(k):
    folder=ROOT/f"evidence/external-v{k}"
    file=folder/"manifest.json"
    need(sha(file)==LOCK[k],"manifest")
    m=fetch(file)
    cases=ROOT/f"tests/fresh-v{k}.json"
    need(m["cases_sha256"]==sha(cases) and m["origin"]=="synthetic" and m["synthesizer"]=="eSpeak NG","suite")
    todo=[]
    for case in fetch(cases)["cases"]:
        for start in LANG:
            for i,s in enumerate(case[start],1):
                lang=s.get("input_lang",s["voice"])
                rel=f"{start}/{case['id']}-{i}.wav"
                rec=m["files"][rel]
                need(rec["voice"]==lang and rec["sha256"]==sha(folder/rel),"wav")
                todo.append(dict(key=f"v{k}/{rel}",case=case['id'],lang=lang,voice=m['voices'][lang]['id'],
                                 path=folder/rel,ref=s["input"],digest=rec['sha256']))
    need(len(todo)==len(m['files'])==50 and Counter(x["lang"] for x in todo)=={'ru':25,'kk':25}, "coverage")
    return todo

def edits(a,b):
    prev=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        row=[i]
        for j,y in enumerate(b,1):
            row.append(min(prev[j]+1,row[-1]+1,prev[j-1]+(x!=y)))
        prev=row
    return prev[-1]

def numbers(s):
    return re.findall(r"\d+(?:-\d+)*",s)

def feature_variants(x):
    # Identical noise pattern at different levels. Deterministic, independent of reference or filename.
    rng=np.random.Generator(np.random.PCG64(28))
    z=rng.standard_normal(len(x))
    z/=np.std(z)
    freq=np.fft.rfftfreq(len(x),d=1/16000)
    pink=np.fft.irfft(np.fft.rfft(z)/np.sqrt(np.maximum(freq,70)),n=len(x))
    pink/=np.std(pink)
    for mode in MODES:
        sample=x
        if mode.startswith(("white","pink")):
            noise=z if mode.startswith("white") else pink
            sample=np.clip(x+noise*10**(-int(mode.split('-')[1])/20),-1,1).astype("<f4")
        if mode.startswith("speed"):
            speed=int(mode.split('-')[1])/100
            sample=np.interp(np.arange(round(len(x)/speed))*speed,np.arange(len(x)),x).astype("<f4")
        mel=giga.features(sample)
        if mode.startswith("vtln"):
            # Warp the input spectrum at constant duration. Bilinear frequency map, DC/Nyquist fixed.
            alpha=int(mode.split('-')[1])/100
            high=2595*np.log10(1+8000/700)
            freq=700*(10**(np.arange(1,65)*high/(65*2595))-1)
            src=freq/8000
            hz=8000*alpha*src/(1+(alpha-1)*src)
            pos=np.interp(hz,freq,np.arange(64))[:,None]
            lo=np.floor(pos).astype(int)
            hi=np.minimum(lo+1,63)
            mel=np.ascontiguousarray(mel[lo[:,0]]*(1-(pos-lo))+mel[hi[:,0]]*(pos-lo),dtype=np.float32)
        yield mode,mel

def infer(model,x):
    result={}
    for mode,mel in feature_variants(x):
        logits=model._forward(mel)
        for p in PENALTIES:
            scores=logits.copy()
            scores[:,giga.BLANK]-=p
            result[f"{mode}/b{p:g}"]=giga._greedy(scores,model.labels)[0]
    return result

def binding():
    need(sha(Path(giga.__file__))==ENGINE,"Giga source")
    need(sha(MODELS/'model.int8.onnx')==giga.MODEL_SHA256,"weights")
    need(sha(MODELS/'tokens.txt')==giga.TOKENS_SHA256,"tokens")
    return dict(protocol=sha(Path(__file__)),model=giga.MODEL_SHA256,tokens=giga.TOKENS_SHA256,
                decoder=ENGINE,python=sys.version.split()[0],onnxruntime=importlib.metadata.version('onnxruntime'),
                machine=platform.machine(),numpy=np.__version__,threads=1,
                normalize=fingerprint('engine.py','NUM = {}','STOP = set('),
                pcm=fingerprint('speech.py','def resample','def speech_like'),
                manifests={str(k):v for k,v in LOCK.items()},dev=list(DEV),control=list(HOLD),
                modes=list(MODES),penalties=list(PENALTIES))

def counters(gold,text):
    n,m=numbers(gold),numbers(text)
    return dict(words=len(gold.split()),edits=edits(gold.split(),text.split()),exact=int(gold==text),
                empty=int(not text),numbers=int(bool(n)),match=int(bool(n) and n==m),
                missing=int(bool(n) and not m),wrong=int(bool(n and m) and n!=m),
                inserted=int(not n and bool(m)))

def score(k,items,records):
    seen={}
    names={f"{name}/b{p:g}" for name in MODES for p in PENALTIES}
    for item in items:
        key=item["key"]
        rec=records[key]
        lang=item["lang"]
        ref=normalize(item["ref"],lang)
        need(set(rec)==names,"candidate count")
        seen[key]={mode:counters(ref,normalize(raw,lang)) for mode,raw in rec.items()}
    return seen

def totals(rows):
    data={}
    for row in rows:
        for name,counts in row.items():
            data.setdefault(name,Counter()).update(counts)
    return {k:dict(v,wer=v['edits']/v['words']) for k,v in data.items()}

def choose(rows):
    # Reference data from development only. No number regressions on any example, including intrusions.
    base="base/b0"
    summary=totals(rows)
    order=[f"{name}/b{p:g}" for name in MODES for p in PENALTIES]
    def risk(name):
        return any(row[name]['wrong']>row[base]['wrong'] or row[name]['inserted']>row[base]['inserted']
                   or row[name]['match']<row[base]['match'] for row in rows)
    def rank(name):
        c=summary[name]
        return c['edits'],-c['match'],c['wrong']+c['inserted'],-c['exact'],order.index(name)
    return dict(greedy=base,best_wer=min(order,key=rank),
                guarded=min((name for name in order if not risk(name)),key=rank))

def main():
    start=time.process_time()
    index=DIR/'binding.json'
    meta=binding()
    if index.exists(): need(fetch(index)==meta,"benchmark configuration changed")
    else: dump(index,meta)
    verify="--verify" in sys.argv
    model=None
    grouped={}
    clock=time.perf_counter()
    for part,series in [('dev',DEV),('control',HOLD)]:
        for k in series:
            items=examples(k)
            output=DIR/f'v{k}.json'
            records=fetch(output) if output.exists() else {}
            for j,item in enumerate(items,1):
                key=item['key']
                if key in records: continue
                need(not verify,"Missing row in verification")
                need(time.process_time()-start<570,'CPU guard')
                if model is None: model=giga.Giga(MODELS,threads=1)
                values=load_wav(item["path"])
                need(values.ndim==1 and 0<len(values)<480000,"audio length")
                records[key]=infer(model,values)
                dump(output,records)
                if j%5==0: print(k,j,'cpu',round(time.process_time()-start,2),'wall',round(time.perf_counter()-clock,2),flush=True)
                time.sleep(.07)
            need(set(records)=={x['key'] for x in items},"wrong input inventory")
            grouped[k]=score(k,items,records)
        if part=='dev':
            chosen={}
            for lang in LANG:
                rows=[grouped[k][row['key']] for k in DEV for row in examples(k) if row['lang']==lang]
                chosen[lang]=choose(rows)
            selection=DIR/'selection.json'
            lock=dict(binding=sha(index),records={str(k):sha(DIR/f'v{k}.json') for k in DEV},selected=chosen)
            if selection.exists(): need(lock==fetch(selection),"development selection changed")
            else:
                need(not verify and not any((DIR/f'v{k}.json').exists() for k in HOLD),"premature control")
                dump(selection,lock)
            print(chosen,flush=True)
    print('CPU',time.process_time()-start,'wall',time.perf_counter()-clock,'rss',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,flush=True)
if __name__=='__main__':main()
