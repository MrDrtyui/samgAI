"""Independent acoustic corroboration on synthetic controls, never queries a database."""
import hashlib
import json
from pathlib import Path
import sys
import wave

import numpy as np

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from giga import Giga
from speech import load_wav
from voice_text import cardinal
from voice_vosk import Vosk
from voice_worker import LocalModels, recognition, reference_path, _values

OUT = Path(__file__).resolve().parent
AUDIO = OUT / "inputs"
AUDIO.mkdir(exist_ok=True)
STORE = OUT / "result.json"
SPEEDS = (0.90, 1.10)
require = (1, 2, 6, 9, 10, 11, 15, 16, 19, 20, 21, 25, 31, 33, 50, 65, 77, 101, 110, 121)
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def controls():
    for key,(lang,checksum,numbers,q) in json.loads((OUT/'replay.json').read_bytes()).items():
        path=AUDIO/key
        assert sha(path)==checksum
        yield path.stem, lang, path, numbers, q
    speaker = LocalModels(ROOT)
    for lang in ('ru','kk'):
        for i, num in enumerate(require):
            name = lang + '-' + str(num)
            number = cardinal(num,lang)
            q = (("Пожалуйста, прочитайте статью " + number) if lang=='ru'
                 else (number + " бапты оқып беріңіз"))
            path = AUDIO/(name+'.wav')
            if not path.exists():
                info, raw = speaker.synthesize(q, lang, [-1,0,1][i%3], None)
                with wave.open(str(path), "wb") as o:
                    o.setparams((1,2,info["sr"],0,"NONE","NONE"))
                    o.writeframes(raw)
            yield name, lang, path, [str(num)], q

def check(pcm, lang):
    # No case number, expected transcript, name or list of values reaches the rule.
    v, vw = vosk.decode(pcm,lang)
    c, cw = ctc.decode(pcm)
    transcript = recognition(lang, v, vw, "vosk")
    path = reference_path(v,lang)
    row = {"base": [v,vw,c,cw], "uncertain":transcript["uncertain_number"], "extra":[]}
    if not (transcript['uncertain_number'] and v == c and v and
            len(path)==2 and "article" in path and len(_values(path))==1 and
            _values(path)[0].isdigit() and min((p for _,p in cw),default=0)>=.85):
        return row
    pad = np.pad(pcm,(400,3200))
    a,w = vosk.decode(pad,lang)
    row["extra"].append([a,w])
    if a!=v or not recognition(lang,a,w,"vosk")["text"]:
        return row
    for speed in SPEEDS:
        x=np.interp(np.arange(round(len(pcm)/speed))*speed,np.arange(len(pcm)),pcm).astype("<f4")
        a,w=ctc.decode(x)
        b,y=vosk.decode(x,lang)
        row["extra"].append([a,w,b,y])
        if a!=v or min((p for _,p in w), default=0)<.38 or reference_path(b, lang)!=path:
            return row
    row['confirmed'] = _values(path)
    return row

if __name__ == "__main__":
    vosk=Vosk(ROOT/'models')
    ctc=Giga(ROOT/'models/giga')
    data={}
    for name,lang,file,expected,text in controls():
        data[name] = {"expected":expected,"text":text,"input_sha256":sha(file),
                      **check(load_wav(file),lang)}
        STORE.with_suffix('.part').write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
        STORE.with_suffix('.part').replace(STORE)
        print(name, data[name]['uncertain'],data[name].get('confirmed'),flush=True)
