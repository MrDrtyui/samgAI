#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p dist
swiftc -module-cache-path "${TMPDIR:-/tmp}/samgai-swift-cache" Host.swift -o dist/Host
swiftc -module-cache-path "${TMPDIR:-/tmp}/samgai-swift-cache" LocalSpeech.swift -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker Speech.plist -o dist/LocalSpeech
if [ "${1:-}" = "--host" ]; then exit; fi
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python models.py
.venv/bin/python models.py --check
.venv/bin/python -m unittest discover -s tests
.venv/bin/python evaluate.py --semantic
.venv/bin/python -m PyInstaller --clean --noconfirm --onedir --name Samgai --collect-all faster_whisper --collect-all ctranslate2 --collect-all onnxruntime --collect-all _sounddevice_data app.py
cp -R models demo templates index.html pronunciation.json README.md dist/Host dist/LocalSpeech dist/Samgai/
.venv/bin/python -m pip freeze > dist/Samgai/versions.txt
