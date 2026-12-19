#!/bin/bash
# macOS arm64. Only the standard shell, system utilities and the supplied CPU runner.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/models" || exit 1
echo 'Проверка Qwen3-4B / Модельді тексеру…'
for name in giga/model.int8.onnx giga/tokens.txt giga/LICENSE; do
  /usr/bin/awk -v key="$name" '$2 == key {n++} END {exit n != 1}' ../model-files.sha256
done
/usr/bin/shasum -a 256 -c ../model-files.sha256
# A sentinel preserves the exact final newline in the system prompt.
prefix="$(/usr/bin/plutil -extract prefix raw -n llm/chat.json && printf '.')"
prefix=${prefix%.}
suffix="$(/usr/bin/plutil -extract suffix raw -n llm/chat.json)"
function samgai_packet {
    printf '%d\n%s' "${#1}" "$1"
}
ru='На какой улице расположен избирательный участок сорок пять?'
kk='Осы сайлауда қандай кандидаттар тіркелді?'
printf 'RU · %s\nKK · %s\n' "$ru" "$kk"
cd runner
result="$(
    {
        samgai_packet "$prefix"
        samgai_packet "{\"previous\": \"\", \"question\": \"$ru\"}$suffix"
        samgai_packet "{\"previous\": \"\", \"question\": \"$kk\"}$suffix"
    } | ./route ../llm/qwen3-4b.gguf ABCDEFGHI
)"
printf '%s\n' "$result" | /usr/bin/awk '
    NF!=2 || $2!~/^[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$/ || $2<0 || $2>1 {bad=1}
    NR==1 {print "RU", $1, $2, "→ find_precinct (B)"; if ($1!="B") bad=1}
    NR==2 {print "KK", $1, $2, "→ list_candidates (C)"; if ($1!="C") bad=1}
    END { if(NR!=2 || bad) exit 1 }
'
echo 'Qwen3 · 2/2 OK'
if [[ -t 0 ]]; then read -r -p 'Enter … ' answer; fi
