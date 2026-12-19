"""Assemble independently verified, unmodified upstream tar trees for the owner.

No unpacking, running or fetching third-party code. Accept the original downloads
or Safari's transparently decompressed .tar files. Input lives outside runtime.
"""
from pathlib import Path
import argparse
import gzip
import hashlib
import io
import json
import tarfile

COMMIT = '724808c5a83f9ef95fdd0db886ba7ba537ff224a'
PIPER = 'piper_tts-1.9.2'
ESPEAK = 'espeak-ng-' + COMMIT
PIPER_SDIST = 'cc3504e9e0d2e38e24526830a665a62b50e9e428787f0bf8aecde59f3243593e'
PIPER_URL = (
    'https://files.pythonhosted.org/packages/00/f2/'
    '633a801ee423c0d8c37f7e18ef9499c1b4fd86bd17e67bcfd4c4801a69e4/piper_tts-1.9.2.tar.gz'
)
ITEMS = {
    PIPER: (PIPER_URL, '026ff60899f8d9d7ec60e1164ac582186728231fbd61894d9162038790206a38'),
    ESPEAK: ('https://codeload.github.com/espeak-ng/espeak-ng/tar.gz/' + COMMIT,
             'e9781f9f9a510a58284220826cffd525a0c5478826dbd12558669c2f2b11337a'),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def assemble(source, target):
    records = {}
    for stem, (url, expected) in ITEMS.items():
        name = stem + '.tar.gz'
        tar = source / (stem + '.tar')
        package = source / name
        if package.is_file():
            with gzip.open(package) as gz:
                data = gz.read(80 << 20)
        else:
            data = tar.read_bytes()
        if digest(data) != expected:
            raise ValueError('Unexpected upstream tar SHA-256: ' + name)
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as tree:
            members = tree.getmembers()
            if stem == PIPER and package.is_file() and digest(package.read_bytes()) == PIPER_SDIST:
                blob = package.read_bytes()
                if COMMIT.encode() not in tree.extractfile(stem + '/CMakeLists.txt').read():
                    raise ValueError('eSpeak NG revision')
            elif stem == PIPER:
                if COMMIT.encode() not in tree.extractfile(stem + '/CMakeLists.txt').read():
                    raise ValueError('eSpeak NG revision')
                # Recreate the PyPI gzip wrapper if Safari removed it.
                buf = io.BytesIO()
                with gzip.GzipFile(filename=tar.name, mode='wb', fileobj=buf,
                                   mtime=int(max(m.mtime for m in members))) as gz:
                    gz.write(data)
                blob = buf.getvalue()
                if digest(blob) != PIPER_SDIST:
                    raise ValueError('Use original PyPI .tar.gz with published SHA-256')
            else:
                if tree.pax_headers.get('comment') != COMMIT:
                    raise ValueError('eSpeak NG git archive')
                blob = package.read_bytes() if package.is_file() else gzip.compress(data, mtime=0)
            if gzip.decompress(blob) != data:
                raise ValueError('Invalid compressed data')
        target.mkdir(parents=True, exist_ok=True)
        output = target / name
        temp = output.with_suffix('.partial')
        temp.write_bytes(blob)
        if digest(temp.read_bytes()) != digest(blob):
            raise OSError('Unable to verify ' + name)
        temp.replace(output)
        records[name] = dict(url=url, tar_sha256=expected, sha256=digest(blob),
                             bytes=len(blob), entries=len(members))
    (target / 'sources.json').write_text(json.dumps(records, indent=2) + '\n', encoding='utf8')
    (target / 'README.md').write_text(
        '# Исходники речевого движка\n\n'
        'Эти архивы хранятся отдельно от посетительских приложений. Внутри находятся '
        'исходники, тексты лицензий и файлы сборки. Хеш архива Piper 1.9.2 совпадает '
        'с опубликованным на PyPI. Ревизия eSpeak NG взята из CMakeLists.txt Piper. '
        'Для eSpeak NG исходный tar с GitHub повторно сжат без правки файлов. '
        'В sources.json сохранены URL, локальные SHA-256 до и после gzip и число записей. '
        'Проверка ревизии не является воспроизведением машинного кода сторонних библиотек.\n\n'
        'Для повторной сборки сохраните оба файла рядом в build/upstream перед сборкой. '
        'Код scripts/upstream.py принимает также исходные tar после снятия gzip. '
        'Состав обновляется только на машине подготовки. Условия внешней передачи '
        'комплекта требуют отдельной проверки, см. NOTICES.md.\n', encoding='utf8')
    return records


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    args = parser.parse_args()
    print(json.dumps(assemble(args.source, args.target), indent=2))
