#!/bin/bash
cd "$(dirname "$0")" || exit 1
./Samgai.app/Contents/MacOS/Samgai --demo --self-check
status=$?
if [[ $status == 0 ]]; then echo "Тексеру сәтті өтті. Самопроверка пройдена."; else echo "Тексеру қатесі. Проверка завершилась с ошибкой."; fi
if [[ -t 0 ]]; then read -r -p "Enter … ";fi
exit "$status"
