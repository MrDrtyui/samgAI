"""Offline declarative check. No Samgai imports, retrieval, or model execution."""
from pathlib import Path
import csv
import hashlib
import json
import re
import unicodedata

D = Path(__file__).resolve().parent
ROOT = D.parents[1]
path = D / 'negatives.json'
digest = hashlib.sha256(path.read_bytes()).hexdigest()
if (D / 'negatives.sha256').read_text().split() != [digest,'negatives.json']:
    raise ValueError('Digest mismatch')
raw = (ROOT / 'tests/acceptance-v1.json').read_bytes()
if hashlib.sha256(raw).hexdigest() != 'b70878084e3ef2340106541080dbb876bebf63acbb971b9a2fb31996c4f4a825':
    raise ValueError('v1 digest mismatch')
source = {r['id']:r for r in json.loads(raw)['cases']}
rows = json.loads(path.read_bytes())
def key(q):
    return tuple(re.findall(r'[^\W_]+',unicodedata.normalize('NFKC', q).casefold().replace('ё','е')))
seen = {key(s['input']) for c in source.values() for l in ('ru','kk') for s in c[l] if s.get('input')}
if len(rows) != 18:
    raise ValueError('Expected 18 pairs')
for i,row in enumerate(rows,1):
    case = source[row['unsafe_id']]
    if not (set(row) == {'id','ru','kk','reason','unsafe_id'} and row['reason'].strip()
            and row['id'] == f'N{i:03}' and case['layer']=='speech' and case['precondition']=='demo'):
        raise ValueError('Invalid label')
    prefix = 'station:' if i<=5 else 'candidates:' if i<=10 else 'faq:' if i<=14 else 'law:'
    for lang in ('ru','kk'):
        t = case[lang][0]
        q = key(row[lang])
        if not (q and q not in seen and t['facts'] and any(s.startswith(prefix) for s in t['sources'])):
            raise ValueError(row['id']+' '+lang)
        seen.add(q)
for suffix in ('','.kk'):
    with (ROOT / ('demo/stations'+suffix+'.csv')).open(encoding='utf-8-sig') as f:
        addresses = {(r['city'],r['number']) for r in csv.DictReader(f, delimiter=';')}
    if addresses.intersection({('Янтарск','45'), ('Янтарск','132'), ('Лазурск','124'),
                               ('Лазурск','54'), ('Изумрудск','123')}):
        raise ValueError('Station now present')
    with (ROOT / ('demo/candidates'+suffix+'.csv')).open(encoding='utf-8-sig') as f:
        people = list(csv.DictReader(f, delimiter=';'))
    if not all(r['campaign']=='training-2026' and r['status']=='registered' and
               r['district'] not in ('Восток','Шығыс') for r in people):
        raise ValueError('Campaign changed')
print('18 RU/KK pairs, 36 unique prompts, 18 source links verified in both languages, groups 5/5/4/4')
print('SHA-256', digest)
