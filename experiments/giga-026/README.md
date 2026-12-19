# Эксперимент GigaAM Multilingual

Проверка распознавания 414 предварительно зафиксированных WAV. Описание декодера в DECODER.md, итоговые таблицы в compare/summary.md. Все метрики из произнесённой речи людей относятся к открытому [FLEURS dev](https://huggingface.co/datasets/google/fleurs), Conneau и соавторы, 2022, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Тексты и аудио людей исключены. Метрики тестов с голосами Piper и eSpeak считаются отдельно. Контрольные суммы итоговых файлов проверяются командой `(cd experiments/giga-026/compare && shasum -a 256 -c SHA256SUMS)`.

Для повтора используйте исходники 0.2.6 и их протоколы, а также конкретные версии зависимостей из compare/checkpoint.json. По инструкции ../fleurs-026/README.md подготовьте локальные записи и таблицы этого корпуса. Файлы selection.json и журналы с метриками должны соответствовать контрольным суммам в протоколе. Сохранённые записи эксперимента можно проверять без повторного декодирования.

Поместите model.int8.onnx, tokens.txt и LICENSE из [ревизии i2z1](https://huggingface.co/i2z1/gigaam-multilingual-ctc-onnx-int8/tree/ba9011bfb2e52cacad5a12e5d9346392d7825c76) в build/giga-026/models. Явно указанная ревизия относится к стороннему экспорту. В следующей версии комплект подготовленных весов включает эти файлы в models/giga.

```sh
.venv/bin/python -B experiments/giga-026/compare.py --preflight
.venv/bin/python -B experiments/giga-026/compare.py
.venv/bin/python -B experiments/giga-026/compare.py --verify
```

Для проверки сохранённого опыта после preflight скопируйте содержимое compare в build/giga-026/compare и запустите только последнюю команду. Новое измерение времени даст иные хеши. Возобновляйте одну и ту же конфигурацию. Изменение программы или версий моделей требует отдельного каталога для нового опыта.
