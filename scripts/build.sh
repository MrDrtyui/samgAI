#!/bin/bash
# Rebuild locally from the model kit. No model downloads in either application.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
if [[ ! -x $PY ]]; then
  python3.12 -m venv .venv
  "$PY" -m pip install -r requirements-mac.txt
fi
if [[ ! -e models/llm/qwen3-4b.gguf ]]; then
  test -e dist/release/models/llm/qwen3-4b.gguf
  mkdir -p models
  rsync -a --exclude='/windows-cpu/' dist/release/models/ models/
fi
mkdir -p evidence build/pe dist/release
if [[ ${SAMGAI_RECOMPILE_LLAMA:-0} == 1 ]];then bash scripts/llm.sh;fi
"$PY" models.py --manifest
"$PY" models.py --check
"$PY" scripts/index.py
bash scripts/win-runner.sh
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 GOCACHE="$PWD/build/go-cache" go build -trimpath -ldflags="-H=windowsgui -s -w" -o build/pe/Samgai.exe native/launch.go
bash scripts/macos.sh
args=()
if [[ ! -e build/audio/wheels/python-3.12.10-embed-amd64.zip || ${SAMGAI_DOWNLOAD_DEPS:-0} == 1 ]]; then args+=(--download);fi
"$PY" scripts/windows_package.py ${args[@]+"${args[@]}"}
"$PY" scripts/release.py package unpack
if [[ ${1:-} != --apps ]]; then
  "$PY" scripts/release.py materials source checksums
fi
