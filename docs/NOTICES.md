# Samgai 0.2.8 · уведомления для внутреннего испытания

Пакеты предназначены для локальной проверки владельцем. Права на внешнее распространение всех компонентов не подтверждены. Не отправляйте копии за пределы организации до отдельной проверки лицензий, условий включения исходников и права использования голосов. Код Samgai и учебные записи предоставлены в рамках проекта владельца. Настоящий документ не изменяет лицензии третьих лиц.

| Компонент | Источник и условия |
|---|---|
| Qwen3-4B Q4_K_M | [Qwen Team, Alibaba Cloud, артефакт Ollama](https://ollama.com/library/qwen3:4b). Apache License 2.0 в models/llm/LICENSE. Байт-в-байт GGUF, своя ограниченная конфигурация вывода |
| llama.cpp и ggml | [ggml-org, b12977](https://github.com/ggml-org/llama.cpp/releases/tag/b12977), MIT. См. LLAMA-LICENSE, GGML-LICENSE. Для libomp см. LLVM с исключениями в OMP-LICENSE либо LICENSE-LLVM-OpenMP |
| Семантическая модель | [sentence-transformers](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2), [экспорт ONNX Xenova](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2). Apache 2.0 у основы. Экспорт int8 не меняли |
| ASR | [Alpha Cephei Vosk](https://alphacephei.com/vosk/models), два малых акустических набора и [API](https://github.com/alphacep/vosk-api), Apache 2.0. Авторы и корпуса в models/vosk-kk/README и vosk-ru/README. [Whisper](https://github.com/openai/whisper) © 2022 OpenAI, [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small), MIT |
| GigaAM Multilingual CTC 220M | [Исходная модель ai-sage](https://huggingface.co/ai-sage/GigaAM-Multilingual), © 2024 GigaChat Team. [Сторонний экспорт i2z1 в ONNX INT8](https://huggingface.co/i2z1/gigaam-multilingual-ctc-onnx-int8/tree/ba9011bfb2e52cacad5a12e5d9346392d7825c76). MIT. Исходный текст лицензии поставляется вместе с весами в `models/giga/LICENSE` и в `licenses/GigaAM-Multilingual.txt` приложения. Экспорт и словарь сохранены без изменений. Локальное извлечение признаков и декодирование реализованы в `giga.py` |
| Синтез | [Piper 1.9.2](https://github.com/OHF-Voice/piper1-gpl), GPL-3.0-or-later, [eSpeak NG](https://github.com/espeak-ng/espeak-ng) GPL-3.0 или новее. См. COPYING и [условия голосов](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md). Голоса распространяются по своим условиям. Исходники Piper 1.9.2 и eSpeak NG с ревизией из CMakeLists.txt и контрольными суммами переданы отдельно в `third-party-src` в папке владельца. До внешней передачи требуется проверить полноту комплекта по GNU GPL |
| Дикторы | [ISSAI, Nazarbayev University, Kazakh TTS](https://github.com/IS2AI/Kazakh_TTS) — в карточке набора данных указана [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Denis](https://github.com/OHF-Voice/voice-datasets) и база rdh — корпуса CC0 по карточке. См. models/tts-*/MODEL_CARD. Условия корпуса сами по себе не удостоверяют право на коммерческое использование сходства голоса. Демо WAV и признаки активации синтезированы локально. Веса не переобучались |
| Программное окружение | CPython (PSF), Go (BSD), NumPy (BSD), tokenizers (Apache-2.0), ONNX Runtime (MIT), CTranslate2 (MIT), cryptography (Apache-2.0/BSD), pypdf (BSD), PyInstaller (GPL и исключение загрузчика), sounddevice и PortAudio (MIT), PyAV (BSD) и его сборка FFmpeg, pywebview (BSD), pythonnet (MIT). Вложения зависимостей см. licenses и метаданные среды. Для Windows проверьте отдельно MSVC-LICENSE.txt и право поставщика распространять Redistributable. Системный WebView2 поставляет Microsoft |
| Материалы | Учебные имена, участки, кампании и набор диалогов вымышлены. Реестр официальных документов предназначен для сверки, условия указаны в data/README.md. Подлинники на машине подготовки не встроены в приложения |

Точные ревизии, назначение и хеши см. в models/manifest.json соответствующей платформы. Используемые в программе модели не вызывают API издателя. Программа не требует учётной записи.

## Контрольные записи разработчика

В эксперименте распознавания речи использован [Google FLEURS](https://huggingface.co/datasets/google/fleurs), Conneau и соавторы, 2022, раздел dev для kk_kz и ru_ru. Лицензия [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Выполнены отбор, приведение к mono 16 кГц, разделение длинных записей на части и нормализация слов для расчёта метрик. В дистрибутив включены код, идентификаторы, контрольные суммы и измерения. Исходные записи FLEURS и их тексты не включены. Корпус не использовался для обучения модели Samgai.

## Проверка исходников синтезатора

Сохранён [исходный архив PyPI](https://pypi.org/project/piper-tts/1.9.2/#files) с SHA-256 `cc3504e9e0d2e38e24526830a665a62b50e9e428787f0bf8aecde59f3243593e`. Проверены 45 Python-файлов на платформу. Файлы двух пакетов соответствуют исходникам после нормализации CRLF. Для [eSpeak NG](https://github.com/espeak-ng/espeak-ng/tree/724808c5a83f9ef95fdd0db886ba7ba537ff224a) проверены идентификатор коммита в заголовке tar и значение GIT_TAG в CMakeLists.txt Piper. Повторно сжатый tar не меняет содержимое исходников. Сопоставление машинного кода нативных расширений путём повторной сборки не выполнялось.

## Файлы для сверки в обоих приложениях

Папка `licenses` находится рядом с `app.py` в Windows и в `Samgai.app/Contents/Resources` на Mac. В ней сохранены следующие уведомления.

- `Whisper-MIT.txt` — [лицензия OpenAI Whisper](https://github.com/openai/whisper/blob/main/LICENSE), © 2022 OpenAI. Отдельный текст для [реализации faster-whisper](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE) расположен в `licenses/faster_whisper-1.2.1.dist-info/LICENSE`.
- `CTranslate2-4.7.1-MIT.txt` — [лицензия CTranslate2 версии 4.7.1](https://github.com/OpenNMT/CTranslate2/blob/v4.7.1/LICENSE), SYSTRAN и авторы OpenNMT.
- `COPYING.GPLv2`, `COPYING.GPLv3`, `COPYING.LGPLv2.1` и `COPYING.LGPLv3` — полные тексты лицензий GNU для сверки. Использованы неизменённые тексты из пакета FFmpeg 9.1 Homebrew. В самих приложениях версия FFmpeg другая.
- `PyAV-17.0.0-origin.json` — SHA-256 двух исходных [пакетов PyAV 17.0.0](https://pypi.org/project/av/17.0.0/#files) и их нативных библиотек до упаковки и подписи. В реестре 24 файла из `av/.dylibs` для macOS и 30 из `av.libs` для Windows. Для проверки итоговых приложений используйте хеши соответствующих ZIP.

## Открытый вопрос по мультимедийным библиотекам

[Лицензия PyAV](https://github.com/PyAV-Org/PyAV/blob/v17.0.0/LICENSE.txt) относится к самой обёртке. Её пакеты включают также библиотеки [сборки FFmpeg](https://github.com/PyAV-Org/pyav-ffmpeg) и сторонние кодеки. This software is based in part on the work of the Independent JPEG Group.

В обоих проверенных файлах libavcodec найдены строки FFmpeg 8.0.1 и LGPL version 3 or later. В строках конфигурации есть `--enable-version3`, `--enable-libx264` и `--enable-libx265`. Флаг `--enable-gpl` там отсутствует. Библиотеки libx264 и libx265 входят в оба пакета. [Уведомления FFmpeg 8.0.1, раздел External libraries](https://github.com/FFmpeg/FFmpeg/blob/n8.0.1/LICENSE.md#external-libraries) указывают на необходимость отдельно учитывать GPL при такой комбинации. Строка версии внутри бинарного файла не разрешает это расхождение.

Внешняя передача комплекта остаётся закрытой. До неё нужно установить происхождение конкретной сборки FFmpeg, проверить условия для каждого кодека, включая OpenH264, и обеспечить предусмотренный применимыми лицензиями доступ к исходникам и инструкциям сборки. Исходники этих библиотек в `third-party-src` отсутствуют. Файлы этой папки относятся к Piper и eSpeak NG. Для Windows остаются отдельные вопросы по MSVC, Intel OpenMP и GCC, перечисленные в `licenses/windows/README.md`.
