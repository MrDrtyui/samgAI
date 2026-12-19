#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
export SAMGAI_HOME="$(mktemp -d)"
for run in 1 2; do
  output=$(printf 'Где участок сто двадцать три?\nЛазурск\nНазови источник\n' | dist/Samgai-lite/Demo.command --console)
  echo "$output" | grep 'данные учебные'
  echo "$output" | grep 'Облачная'
  echo "$output" | grep 'запись 1'
done
PYTHONPATH="$PWD/dist/Samgai-lite" dist/Samgai-lite/runtime/bin/python3.11 -B -m unittest discover -s tests
