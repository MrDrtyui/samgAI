"""Frozen evaluation data and CTC outputs. No application or dialogue."""
import os, sys, json, hashlib, argparse, wave
from pathlib import Path
for key in ("VECLIB_MAXIMUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[key] = "1"
os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1")
sys.dont_write_bytecode = True
BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"experiments/giga-026")]
import numpy as np
import giga
from speech import load_wav

LANGS = ("ru", "kk")
SEED = 154023
OLD = ROOT/"build/giga-026/compare/checkpoint.json"
LOCK = '8d9c10afffb7f136ef34f65dbf71adb262805b607c648bc2787e0d497921eb2c'
FIXTURE = ROOT/"tests/acceptance-v1.json"
MODEL = ROOT/"build/giga-026/models"
CACHE = BASE/"cache"
# All negatives are synthetic pronunciations. Similar-sounding invented names
# are out-of-dictionary strings, not claims that such cities exist.
CONTROLS = {
    "known": ("Лазурск", "Янтарск"),
    "near": ("Лазовск", "Азовск", "Лазорск", "Лазурь", "Лазур", "Лазурский",
             "Лазурный", "Лазурсково", "Янтарс", "Янтас", "Янтарь", "Янтарский",
             "Янтарный", "Антарск", "Янтовск", "Ангарск", "Янтар", "Тарск"),
    "other": ("Астана", "Алматы", "Тараз", "Павлодар", "Уральск", "Костанай",
              "Караганда", "Айыртау", "Минск", "Кокшетау", "Омск", "Абакан"),
}


def req(x, message):
    if not x:
        raise ValueError(message)


def sha(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)+"\n")
    tmp.replace(path)


def primary():
    req(sha(OLD) == LOCK, 'unexpected prior results')
    req(sha(FIXTURE) == 'b70878084e3ef2340106541080dbb876bebf63acbb971b9a2fb31996c4f4a825', 'fixture')
    checkpoint = json.loads(OLD.read_bytes())
    lookup = {r['id']:r for r in checkpoint["rows"] if r['dataset']=='main'}
    req(len(lookup)==268, 'main count')
    for start in LANGS:
        for case in json.loads(FIXTURE.read_bytes())["cases"]:
            if case["layer"] != "speech":
                continue
            for n, step in enumerate(case[start],1):
                id=f"{start}/{case['id']}-{n}.wav"
                prior=lookup.pop(id)
                path=ROOT/"evidence/baseline-025/final-in"/id
                req(prior['sha256']==sha(path) and prior['text']['expected']==step['input']
                    and prior['lang']==step.get("input_lang",step["voice"]), 'old input')
                cities=[s for s in CONTROLS['known'] if s.casefold() in step['input'].casefold()]
                req(len(cities)<=1 and int(bool(cities))==prior["giga_raw"]["city"], 'city label')
                yield dict(id=id,lang=prior["lang"],group="main_city" if cities else "main_no_city",
                           expected=cities[0] if cities else None, text=step["input"],
                           path=str(path.relative_to(ROOT)), prior=prior["text"]["giga_raw"])
    req(not lookup, "coverage")


def controls(lang):
    for group, names in CONTROLS.items():
        for name in names:
            examples = [name]
            if lang=="kk":
                examples += [f"{name} қаласында учаске қайда?"]
            else:
                examples += [f"Нужен город {name}, участок сорок пять."]
            if group=="known":
                examples += ([f"В {name}е где мой участок?", f"Город {name}.", f"Проверьте адрес в {name}е.",
                              f"Нет, в {name}е."] if lang=="ru" else
                             [f"{name} қаласы.", f"{name}ідегі учаскемді табыңыз.", f"Мен {name} қаласында тұрамын.",
                              f"{name}іде ше?"])
            for text in examples:
                yield group,text,name if group=="known" else None
    both = (["Янтарск или Лазурск?", "Лазурск или Янтарск?", "Лазурск и Янтарск.",
             "Янтарск и Лазурск.", "Лазурск или Алматы?", "Тараз или Янтарск?",
             "Нет, не Янтарск.", "Не Лазурск."] if lang=="ru" else
            ["Янтарск па, Лазурск пе?", "Лазурск пе, Янтарск па?", "Янтарск және Лазурск.",
             "Лазурск пен Янтарск.", "Янтарск не Алматы?", "Тараз немесе Лазурск?",
             "Жоқ, Янтарск емес.", "Лазурск емес."])
    for text in both:
        yield "ambiguous",text,None


def plan():
    rows=list(primary())
    for lang in LANGS:
        for i,(group,text,expected) in enumerate(controls(lang),1):
            id=f"controls/{lang}/{i:03d}.wav"
            rows.append(dict(id=id,lang=lang,group=group,expected=expected,text=text,
                         speaker=(i%6 if lang=="kk" else 0), speed=[1.,1.08,.92][i%3],
                         path=str((BASE/id).relative_to(ROOT))))
    req(len(rows)==428 and len({r['id'] for r in rows})==428,'inventory')
    return rows


def piper(lang):
    from piper_tts import PiperVoice
    from piper_tts.config import PiperConfig
    import onnxruntime as ort
    ort.disable_telemetry_events()
    ort.set_seed(SEED)
    options=ort.SessionOptions()
    options.intra_op_num_threads=options.inter_op_num_threads=1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model=next((ROOT/f'models/tts-{lang}').glob("*.onnx"))
    config=Path(str(model)+".json")
    voice=PiperVoice(session=ort.InferenceSession(str(model),sess_options=options,providers=["CPUExecutionProvider"]),
                     config=PiperConfig.from_dict(json.loads(config.read_bytes())),download_dir=BASE)
    return voice, {str(p.relative_to(ROOT)):sha(p) for p in (model,config)}


def prepare():
    from piper_tts import SynthesisConfig
    rows=plan()
    if (BASE/'manifest.json').exists():
        meta=json.loads((BASE/'manifest.json').read_bytes())
        req(meta["rows"]==rows,'plan changed')
        for path,value in meta['sha256'].items():
            req(sha(ROOT/path)==value,'files changed')
        return meta
    files={str(p.relative_to(ROOT)):sha(p) for p in (Path(__file__),Path(giga.__file__),FIXTURE,OLD,
            ROOT/'speech.py',MODEL/'model.int8.onnx',MODEL/'tokens.txt',
            ROOT/'demo/stations.csv',ROOT/'demo/stations.kk.csv')}
    for lang in LANGS:
        voice,source=piper(lang)
        files.update(source)
        for r in rows:
            if r["lang"]!=lang or not r["id"].startswith('controls/'):
                continue
            path=ROOT/r['path']
            path.parent.mkdir(exist_ok=True,parents=True)
            with wave.open(str(path),'wb') as f:
                voice.synthesize_wav(r["text"],f,SynthesisConfig(speaker_id=r['speaker'],length_scale=r['speed']))
            x=load_wav(path)
            req(len(x)>3000 and np.max(np.abs(x))>.1,'silent controls')
        del voice
        print(lang,'controls complete',flush=True)
    files.update({r["path"]:sha(ROOT/r["path"]) for r in rows})
    manifest=dict(rows=rows,sha256=files,n=len(rows),threads=1,seed=SEED)
    save(BASE/'manifest.json',manifest)
    return manifest


def decode(meta):
    CACHE.mkdir(exist_ok=True)
    index=BASE/"outputs.json"
    if index.exists():
        data=json.loads(index.read_bytes())
        req(data["manifest"]==sha(BASE/'manifest.json'), 'changed manifest')
    else:
        data=dict(manifest=sha(BASE/'manifest.json'),rows=[])
    model=None
    for i,r in enumerate(meta['rows']):
        path=CACHE/f"{i:03d}.npy"
        if i < len(data["rows"]):
            entry=data['rows'][i]
            req(entry["id"]==r["id"] and entry["scores"]==sha(path),'cache integrity')
            continue
        if model is None:
            model=giga.Giga(MODEL,threads=1)
        x=load_wav(ROOT/r["path"])
        p=model._forward(giga.features(x))
        text,_=giga._greedy(p,model.labels)
        if "prior" in r:
            req(r["prior"]==text,'previous decode differs')
        np.save(path,p,allow_pickle=False)
        data['rows'].append(dict(id=r["id"],text=text,scores=sha(path)))
        save(index,data)
        if (i+1)%50==0:
            print('CTC',i+1,flush=True)
    req(len(data['rows'])==len(meta['rows']),'missing outputs')
    print('verified',len(data['rows']),sha(index),flush=True)


if __name__=="__main__":
    decode(prepare())
