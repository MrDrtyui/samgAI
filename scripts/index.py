from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from materials import Store, demo
from engine import Index, Encoder


def create():
    dst = root / "build/demo.sqlite"
    dst.parent.mkdir(exist_ok=True)
    path = dst.with_suffix(".tmp")
    path.unlink(missing_ok=True)
    enc = (
        Encoder(root / "models/semantic")
        if (root / "models/semantic/model_quantized.onnx").is_file()
        else None
    )
    ix = Index(Store(path), enc, demo(root))
    if not ix.store.load()[0]:
        raise ValueError("index")
    path.replace(dst)


if __name__ == "__main__":
    create()
