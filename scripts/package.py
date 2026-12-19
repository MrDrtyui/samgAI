"""Архивы без персональных данных, сборочных кэшей, пароля и базы."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import file_digest

root = Path(__file__).resolve().parents[1]
dist = root / "dist"
def files(path):
    if path.is_file():
        yield path
    else:
        for p in path.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store":
                yield p

def archive(name, inputs, base):
    target = dist / name
    with ZipFile(target,"w",ZIP_DEFLATED) as z:
        for p in inputs:
            for item in files(p):
                z.write(item, item.relative_to(base))
    with ZipFile(target) as z:
        assert z.testzip() is None
    with target.open("rb") as f:
        print(target.name, target.stat().st_size, file_digest(f,"sha256").hexdigest())

if __name__=="__main__":
    dist.mkdir(exist_ok=True)
    sources=[*root.glob("*.py"),*(root/x for x in ["scripts","README.md","PLAN.md","requirements.txt","index.html","pronunciation.json","demo","templates","tests","Host.swift","LocalSpeech.swift","Speech.plist"])]
    archive("Samgai-windows-source.zip",sources,root)
    lite=dist/"Samgai-lite"
    if lite.exists():
        for name in ["README.md","PLAN.md"]:
            (lite/name).write_bytes((root/name).read_bytes())
        archive("Samgai-mac-arm64-lite.zip",[lite],dist)
