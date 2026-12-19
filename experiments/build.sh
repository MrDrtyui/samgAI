#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
mkdir -p build
L=/opt/homebrew/opt/llama.cpp
G=/opt/homebrew/opt/ggml
clang++ -std=c++17 -Wno-deprecated-declarations -Wl,-headerpad_max_install_names -O3 experiments/features.cpp -o build/samgai-features -I"$L/include" -I"$G/include" -L"$L/lib" -L"$G/lib" -lllama -lggml -lggml-base -Wl,-rpath,"$G/lib" -Wl,-rpath,"$L/lib"
# All backends must share one ggml and OpenMP runtime.
exe=build/samgai-features
otool -L "$exe" | awk '/^\t\/opt\/homebrew/{print $1}' | while read -r dep; do
  install_name_tool -change "$dep" "@loader_path/../models/runner/${dep##*/}" "$exe" 2>/dev/null
done
codesign --force -s - "$exe"
