# Samgai · уведомления к сборке Windows x64

**Статус на 16 декабря 2026 года — внутренняя сверка.** Разрешение на внешнюю передачу комплекта не подтверждено. Перед передачей ответственное лицо проверяет конкретную сборку, происхождение сторонних бинарных файлов, применимые договоры и комплект соответствующих исходных текстов. Ниже даны сведения для этой проверки. Они дополняют `NOTICES.md` и исходные файлы лицензий.

В [реестре происхождения](ORIGINS.json) сопоставлены SHA-256 выбранных DLL с файлами исходных пакетов. Поле `pe_file_version` взято из ресурса версии Windows. Значение `null` означает, что такой номер не найден. В одном пакете могут использоваться несколько версий вспомогательных библиотек. В корне приложения `windows-build.json` содержит хеши исходных зависимостей и статус проверки. Каталог `models` имеет отдельный манифест.

## Загрузчик .NET и библиотека распознавания

| Компонент | Уведомление и происхождение |
|---|---|
| Python.NET 3.0.5 | [Текст MIT](pythonnet-3.0.5-MIT.txt) получен из [тега v3.0.5](https://raw.githubusercontent.com/pythonnet/pythonnet/v3.0.5/LICENSE) проекта Python.NET. Библиотека `Python.Runtime.dll` имеет версию 3.0.5.0. |
| clr-loader 0.2.7.post0 | [Текст MIT](clr-loader-0.2.7.post0-MIT.txt) взят из файла LICENSE исходного [выпуска PyPI](https://pypi.org/project/clr-loader/0.2.7.post0/#files). Совпадает с [лицензией тега v0.2.7](https://raw.githubusercontent.com/pythonnet/clr-loader/v0.2.7/LICENSE). Все 15 модулей Python в исходном архиве и wheel совпадают при сравнении по строкам. |
| CTranslate2 4.7.1 | [Текст MIT](CTranslate2-4.7.1-MIT.txt) получен из [тега v4.7.1](https://raw.githubusercontent.com/OpenNMT/CTranslate2/v4.7.1/LICENSE) проекта OpenNMT. Сведения об используемых сторонних библиотеках приведены ниже. |

Во всех трёх случаях при копировании программы или её существенной части сохраняйте уведомления правообладателей и текст разрешения. Вспомогательные DLL проверяются отдельно.

## MinGW-w64 и GCC

Библиотеки встречаются в двух вариантах. В `models/runner/vosk` находятся файлы из пакета Vosk 0.3.45. В `runtime/Lib/site-packages/av.libs` находятся библиотеки из PyAV 17.0.0 с дополнительным идентификатором в имени. Хеши этих двух комплектов различаются.

- Для `libwinpthread-1*.dll` приложен [текст MinGW-w64](mingw-w64-winpthreads-COPYING.txt) из [официального дерева winpthreads](https://raw.githubusercontent.com/mingw-w64/mingw-w64/master/mingw-w64-libraries/winpthreads/COPYING) с условиями для кода Lockless Inc. Сохраняйте уведомления, условия и отказ от гарантий. Не используйте имена правообладателей для продвижения продукта без разрешения. Два бинарных файла имеют ресурс версии 1.0.0.0, но разные годы в уведомлениях. Точные коммиты сборок из wheel не установлены.
- Для `libstdc++-6*.dll` и `libgcc_s_seh-1*.dll` приложены [GPL версии 3](GPL-3.0.txt) и [GCC Runtime Library Exception 3.1](GCC-Runtime-Library-Exception-3.1.txt). Первый текст скопирован без изменений из COPYING пакета Piper 1.9.2, второй — из COPYING.RUNTIME установленного GCC 16.2.0. Это версии документов. Они не определяют версию компилятора Windows. Внутри файлов libgcc встречаются строки GCC 10 в пакете Vosk и GCC 15 в пакете PyAV.
- См. [пояснение GCC об исключении](https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html) и [раздел 6 GPLv3](https://gcc.gnu.org/onlinedocs/libstdc++/manual/appendix_gpl.html). Проверяйте применимость исключения к конкретным библиотекам и процессу компиляции. При отдельной передаче DLL необходимо проверить условия на саму библиотеку, в том числе способ предоставления соответствующего исходного кода. Архив исходников Samgai не содержит полных исходников этих библиотек.

## Microsoft Visual C++ Runtime

В [уведомлении wheel](Microsoft-VC-Runtime-wheel-NOTICE.txt) приведена выдержка из перечня для Visual Studio 2022. Оригинал находится также в `models/runner/MSVC-LICENSE.txt`. Идентификатор пакета `msvc_runtime` — 14.51.36231. В его файлах `msvcp140*`, `concrt140.dll` и `vcruntime140_threads.dll`, совпавших с составом приложения, указан номер 14.51.36247.0. Файлы `vcruntime140.dll` и `vcruntime140_1.dll` версии 14.42.34438.0 совпадают по SHA-256 с пакетом Python 3.12.10 для встраивания. В NumPy есть собственный файл `msvcp140-*.dll` версии 14.40.33810.0.

Сопоставьте конкретные файлы и права поставщика с [условиями Visual Studio 2022](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution) и [перечнем для Visual Studio 2026](https://learn.microsoft.com/en-us/visualstudio/releases/2026/redistribution). Проверьте наличие применимой лицензии, разрешённый состав и сохранение оригинальных файлов. Компоненты отладочной сборки из каталогов debug_nonredist не предназначены для передачи. Уведомление из wheel само по себе не подтверждает право владельца распространять этот комплект.

## NVIDIA cuDNN в исходном пакете

В оригинальном wheel CTranslate2 присутствует `cudnn64_9.dll` версии 9.10.2.21. Для сборки Samgai, рассчитанной на работу на CPU, этот файл исключается. В реестре происхождения он отмечен отдельно как содержимое исходного wheel. Самостоятельная переустановка wheel может вернуть файл.

[Лицензия NVIDIA cuDNN 9.10.2](https://docs.nvidia.com/deeplearning/cudnn/backend/v9.10.2/reference/eula.html) в дополнении ограничивает область применения системами с графическими процессорами NVIDIA. Упоминание DLL в перечне распространяемых частей действует с условиями соглашения. Перед отдельной сборкой для GPU проверьте назначение системы, дополнительную функциональность приложения, ограничение доступа к компонентам, условия для получателя, требования об уведомлениях и [сторонние компоненты](https://docs.nvidia.com/deeplearning/cudnn/backend/v9.10.2/reference/acknowledgements.html). Включение cuDNN не входит в проверенную конфигурацию CPU.

## Intel OpenMP

Файл `libiomp5md.dll` из CTranslate2 совпал байт в байт с библиотекой из [официального пакета Intel OpenMP 2025.3.0 для Windows x64](https://pypi.org/project/intel-openmp/2025.3.0/#files). Проверен SHA-256 wheel и хеш самой DLL. Из этого wheel без изменения содержимого приложены [соглашение Intel для инструментов разработчика, август 2024 года](intel-openmp-2025.3.0-LICENSE.txt) и [уведомления сторонних компонентов](intel-openmp-2025.3.0-third-party-programs.txt). Для чтения англоязычного соглашения выберите Windows-1252. Указанная библиотека отличается от `libomp.dll` в каталоге llama.cpp.

Сверьте разделы 1.I и 2.1.D соглашения, условия лицензии получателя и ограничения ответственности. В просмотренном wheel отсутствует отдельный список redist, явно перечисляющий эту DLL. Право дальнейшей передачи именно этого файла остаётся открытым. См. [инструкцию Intel по библиотекам](https://www.intel.com/content/www/us/en/docs/dpcpp-cpp-compiler/developer-guide-reference/2025-2/redistribute-libraries-when-deploying-apps.html) и [перечень соглашений Intel](https://www.intel.com/content/www/us/en/developer/articles/license/end-user-license-agreement.html).
