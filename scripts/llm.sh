#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
L=/opt/homebrew/opt/llama.cpp
G=/opt/homebrew/opt/ggml
O=/opt/homebrew/opt/libomp
d=models/runner
mkdir -p "$d"
clang++ -O3 -std=c++17 -Wno-deprecated-declarations native/route.cpp -I"$L/include" -I"$G/include" -L"$L/lib" -L"$G/lib" -lllama -lggml -lggml-base -Wl,-headerpad_max_install_names -Wl,-rpath,@loader_path -o "$d/route"
cp "$L/LICENSE" "$d/LLAMA-LICENSE"
cp "$G/LICENSE" "$d/GGML-LICENSE"
cp "$O/LICENSE.TXT" "$d/OMP-LICENSE"
cp -L "$O/lib/libomp.dylib" "$L/lib/libllama.1.dylib" "$G/lib/libggml.1.dylib" "$G/lib/libggml-base.1.dylib" "$G"/libexec/libggml-blas.so "$G"/libexec/libggml-cpu*.so "$d/"
cd "$d"
for f in route *.dylib *.so; do
  chmod u+w "$f"
  otool -L "$f" | awk '/^\t(\/opt\/homebrew|@rpath)/{print $1}' | while read -r p; do
    install_name_tool -change "$p" "@loader_path/${p##*/}" "$f" 2>/dev/null
  done
  if [[ $f == *.dylib ]]; then install_name_tool -id "@loader_path/$f" "$f" 2>/dev/null; fi
  codesign --force -s - "$f"
done
