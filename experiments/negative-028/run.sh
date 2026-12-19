#!/bin/sh
set -eu
here=$(CDPATH= cd "$(dirname "$0")" && pwd -P)
cd "$here/../.."
exec .venv/bin/python -I -B "$here/run.py" "$@"
