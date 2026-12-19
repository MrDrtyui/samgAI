#!/bin/bash
# Re-decode output PCM, never synthesize substitutes or overwrite the main gate.
set -euo pipefail
cd "$(dirname "$0")/../.."
v="${1:?Expected 027 or 028}"
case "$v" in 027|028) ;; *) exit 2;;esac
P=.venv/bin/python
list=S001,S010,S019,S021,S028,S035,S036,S043,S050,S051,S058,S065,S069,S074,S080,S081,S085,S090,S092,S093,S094
echo "$list"
"$P" tests/acceptance_reverse.py build/final.json --output "evidence/reverse-small-$v.json" --only "$list" --resume || echo "secondary decoding code $?"
"$P" -I -B experiments/reverse-size/compare.py "$v" "$list"
