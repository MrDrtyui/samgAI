# Samgai 0.2.6 · уведомления для внутреннего испытания

Пакеты предназначены для локальной проверки владельцем. Права на внешнее распространение всех компонентов не подтверждены. Не отправляйте копии за пределы организации до отдельной проверки лицензий, условий включения исходников и права использования голосов. Код Samgai и учебные записи предоставлены в рамках проекта владельца. Настоящий документ не изменяет лицензии третьих лиц.

| Компонент | Источник и условия |
|---|---|
| Qwen3-4B Q4_K_M | [Qwen Team, Alibaba Cloud, артефакт Ollama](https://ollama.com/library/qwen3:4b). Apache License 2.0 в models/llm/LICENSE. Байт-в-байт GGUF, своя ограниченная конфигурация вывода |
| llama.cpp и ggml | [ggml-org, b12977](https://github.com/ggml-org/llama.cpp/releases/tag/b12977), MIT. См. LLAMA-LICENSE, GGML-LICENSE. Для libomp см. LLVM с исключениями в OMP-LICENSE либо LICENSE-LLVM-OpenMP |
| Семантическая модель | [sentence-transformers](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2), [экспорт ONNX Xenova](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2). Apache 2.0 у основы. Экспорт int8 не меняли |
| ASR | [Alpha Cephei Vosk](https://alphacephei.com/vosk/models), два малых акустических набора и [API](https://github.com/alphacep/vosk-api), Apache 2.0. Авторы и корпуса в models/vosk-kk/README и vosk-ru/README. [Whisper](https://github.com/openai/whisper) © 2022 OpenAI, [faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small), MIT |
| Синтез | [Piper 1.9.2](https://github.com/OHF-Voice/piper1-gpl), GPL-3.0-or-later, [eSpeak NG](https://github.com/espeak-ng/espeak-ng) GPL-3.0 или новее. См. COPYING и [условия голосов](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md). Голоса распространяются по своим условиям. Исходники Piper 1.9.2 и eSpeak NG с ревизией из CMakeLists.txt и контрольными суммами переданы отдельно в `third-party-src` в папке владельца. До внешней передачи требуется проверить полноту комплекта по GNU GPL |
| Дикторы | [ISSAI, Nazarbayev University, Kazakh TTS](https://github.com/IS2AI/Kazakh_TTS) — в карточке набора данных указана [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Denis](https://github.com/OHF-Voice/voice-datasets) и база rdh — корпуса CC0 по карточке. См. models/tts-*/MODEL_CARD. Условия корпуса сами по себе не удостоверяют право на коммерческое использование сходства голоса. Демо WAV и признаки активации синтезированы локально. Веса не переобучались |
| Программное окружение | CPython (PSF), Go (BSD), NumPy (BSD), tokenizers (Apache-2.0), ONNX Runtime (MIT), CTranslate2 (MIT), cryptography (Apache-2.0/BSD), pypdf (BSD), PyInstaller (GPL и исключение загрузчика), sounddevice и PortAudio (MIT), PyAV (BSD) и его сборка FFmpeg, pywebview (BSD), pythonnet (MIT). Вложения зависимостей см. licenses и метаданные среды. Для Windows проверьте отдельно MSVC-LICENSE.txt и право поставщика распространять Redistributable. Системный WebView2 поставляет Microsoft |
| Материалы | Учебные имена, участки, кампании и набор диалогов вымышлены. Реестр официальных документов предназначен для сверки, условия указаны в data/README.md. Подлинники на машине подготовки не встроены в приложения |

Точные ревизии, назначение и хеши см. в models/manifest.json соответствующей платформы. Используемые в программе модели не вызывают API издателя. Программа не требует учётной записи.

## Контрольные записи разработчика

В эксперименте распознавания речи использован [Google FLEURS](https://huggingface.co/datasets/google/fleurs), Conneau и соавторы, 2022, раздел dev для kk_kz и ru_ru. Лицензия [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Выполнены отбор, приведение к mono 16 кГц, разделение длинных записей на части и нормализация слов для расчёта метрик. В дистрибутив включены код, идентификаторы, контрольные суммы и измерения. Исходные записи FLEURS и их тексты не включены. Корпус не использовался для обучения модели Samgai.

## Проверка исходников синтезатора

Сохранён [исходный архив PyPI](https://pypi.org/project/piper-tts/1.9.2/#files) с SHA-256 `cc3504e9e0d2e38e24526830a665a62b50e9e428787f0bf8aecde59f3243593e`. Проверены 45 Python-файлов на платформу. Файлы двух пакетов соответствуют исходникам после нормализации CRLF. Для [eSpeak NG](https://github.com/espeak-ng/espeak-ng/tree/724808c5a83f9ef95fdd0db886ba7ba537ff224a) проверены идентификатор коммита в заголовке tar и значение GIT_TAG в CMakeLists.txt Piper. Повторно сжатый tar не меняет содержимое исходников. Сопоставление машинного кода нативных расширений путём повторной сборки не выполнялось.
