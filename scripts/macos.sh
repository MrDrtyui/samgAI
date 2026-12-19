#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PYINSTALLER_CONFIG_DIR="$PWD/build/pyi"
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1
PY=.venv/bin/python
if [[ ${1:-} != --assets ]]; then
  swiftc -module-cache-path "${TMPDIR:-/tmp}/samgai-swift-cache" Host.swift -o build/Host
  "$PY" -m PyInstaller --noconfirm --onedir --console --name Samgai --specpath build --distpath build/frozen --workpath build/objects --collect-all faster_whisper --collect-all ctranslate2 --collect-all piper_tts --collect-all _sounddevice_data --collect-binaries onnxruntime --hidden-import giga --copy-metadata tokenizers --copy-metadata huggingface-hub --copy-metadata numpy --copy-metadata ctranslate2 --copy-metadata av --exclude-module webview --exclude-module torch --exclude-module tensorflow app.py
fi
a=build/mac/Samgai.app/Contents
if [[ -d "$a/MacOS/_internal" ]]; then mv "$a/MacOS" "$a/Resources";fi
mkdir -p "$a/MacOS" "$a/Resources"
clang -O2 native/macos.c -o "$a/MacOS/Samgai"
rsync -a --delete build/frozen/Samgai/ "$a/Resources/"
cp -R index.html pronunciation.json build/Host templates demo build/demo.sqlite "$a/Resources/"
mkdir -p "$a/Resources/models"
for asset in models/*; do
  [[ "$asset" == models/windows-cpu || "$asset" == models/__pycache__ ]] && continue
  cp -Rc "$asset" "$a/Resources/models/"
done
"$PY" -B -c 'import sys, models; models.verify(sys.argv[1], {"giga"})' "$a/Resources/models"
"$PY" scripts/notices.py "$a/Resources"
cp -p scripts/Check.command build/mac/
cp Samgai.plist "$a/Info.plist"
codesign --force --sign - "$a/Resources/Host"
codesign --force --sign - build/mac/Samgai.app
codesign --verify --verbose build/mac/Samgai.app
