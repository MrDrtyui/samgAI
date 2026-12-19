#!/bin/bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cd "$here/../.."
if [[ "$(basename "$PWD")" == fleurs-027 && "$(basename "$(dirname "$PWD")")" == build ]]; then
    cd ../..
fi
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1
export VECLIB_MAXIMUM_THREADS=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
P=.venv/bin/python
if [[ "${1:-}" == --metadata ]]; then
    exec "$P" -B "$here/score.py" --metadata
fi
for lang in ru kk; do
    "$P" -B "$here/score.py" --engine giga-vosk --lang "$lang" --resume "$@"
done
"$P" -B "$here/report.py" "$@"
