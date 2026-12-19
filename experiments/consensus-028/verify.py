"""Recompute the table from the measured transcript pairs and original audio."""
from pathlib import Path
import json, sys, hashlib
sys.path.insert(0, str(Path.cwd()))
from voice_worker import reference_path, _values
base=Path(__file__).resolve().parent
records=json.loads((base/'result.json').read_bytes())
assert len(records)==64
for key,r in records.items():
    assert hashlib.sha256((base/'inputs'/(key+'.wav')).read_bytes()).hexdigest()==r['input_sha256']
for replay in (True, False):
    for lang in ('ru','kk'):
        rows=[r for key,r in records.items() if key.startswith(lang+'-') and key[3:].startswith('S')==replay]
        score=[sum(list(_values(reference_path(x['base'][i],lang)))==x['expected'] for x in rows) for i in (0,2)]
        print('replay' if replay else 'control',lang,len(rows),*score,sum(x['uncertain'] for x in rows),sum(bool(x.get('confirmed')) for x in rows))
