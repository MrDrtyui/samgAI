#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
mkdir -p build/pe
LLD=${LLD:-$(rustc --print sysroot)/lib/rustlib/$(rustc -vV | sed -n 's/^host: //p')/bin/rust-lld}
clang -O2 -ffreestanding -fno-stack-protector --target=x86_64-pc-windows-msvc -c native/win_route.c -o build/pe/route.obj
cd build/pe
for lib in kernel32 msvcrt llama ggml;do
  case "$lib" in
    kernel32) symbols="GetStdHandle ReadFile WriteFile ExitProcess";;
    msvcrt) symbols="exp memcpy";;
    ggml) symbols=ggml_backend_load_all_from_path;;
    llama) symbols=$(grep '^API .*llama_' ../../native/win_route.c|sed -E 's/^.*(llama_[a-z_]+)\(.*/\1/');;
  esac
  printf "LIBRARY %s.dll\nEXPORTS\n" "$lib" > "$lib.def"
  printf '%s\n' $symbols >> "$lib.def"
  "$LLD" -flavor link /lib /machine:x64 "/def:$lib.def" "/out:$lib.lib"
done
"$LLD" -flavor link /machine:x64 /entry:start /subsystem:console /nodefaultlib route.obj *.lib /out:route.exe
