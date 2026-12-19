# Проверка распакованной Samgai

**Учебная проверка на выделенном компьютере.** Для короткой пробы достаточно одного архива приложения. Разработка, Python, SDK и интернет не нужны. На Windows x64 графическому окну требуются системные .NET Framework 4.6.2+ и Microsoft Edge WebView2 Runtime 86.0.622.0+. Наличие этих компонентов можно проверить отдельно от запуска окна. На Mac нужен процессор Apple Silicon.

## Подготовка

1. Получите проверенный комплект у ответственного сотрудника. Сравните SHA-256 архива с доверенной копией `SHA256SUMS`. При расхождении остановитесь. Windows EXE не подписан, у Mac локальная подпись ad hoc без нотариального заверения. При блокировке ОС или политикой PowerShell передайте комплект администратору. Не отключайте защиту.
2. Распакуйте ZIP приложения целиком в чистую локальную папку с пробелами и кириллицей, например «Новый пользователь». Оставьте файлы вместе. В Windows в ней появится папка `Samgai`, на Mac — `Samgai.app` и `Check.command`. Первый запуск проверяйте без среды разработки, серверов, пользовательских кешей и исходников. Для автоматизации на Windows заранее перенесите из проверенного пакета исходников один файл `scripts/test-installed.ps1` рядом с папкой `Samgai`.
3. Используйте чистый профиль обычного пользователя без прежней базы. Для технической проверки заранее подготовьте изолированную виртуальную машину без виртуального сетевого адаптера либо согласуйте с администратором локальные правила тестовой среды для Samgai и всех его дочерних процессов. Сеть основной системы и других программ должна оставаться без изменений. Для независимого контроля S091 попросите администратора зарегистрировать попытки подключения приложения и его дочерних процессов на время проверки. Достаточно статусов, времени и перечня процессов без записи содержимого запросов. Без такого наблюдения оставьте сетевую проверку неподтверждённой. Для проверки физических устройств потребуется отдельный прогон на целевом компьютере.
4. Сначала запустите **Check.cmd** в папке Samgai или **Check.command** на Mac. Дождитесь `SELF-CHECK OK` и сообщения об успехе. При ошибке сообщите сотруднику код и этап. Проверка использует учебные WAV без воспроизведения в наушниках. Для проверки первого запуска с измерениями вместо двойного щелчка выполните команду своей ОС ниже на чистом профиле.

## Windows x64

Откройте PowerShell x64 в папке с архивом приложения. Для контроля суммы используйте первую команду до распаковки. Вторая команда сверяет файлы и дважды запускает `Samgai.exe` с учебными входами.

```powershell
Get-FileHash .\Samgai-Windows-x64.zip -Algorithm SHA256
.\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -OutDir .\probe
```

При наличии `SHA256SUMS` рядом с ZIP скрипт проверяет и запись в нём. Для одной сверки файлов и системных предпосылок окна используйте `-Mode Verify` и другую новую папку отчёта. Для режимов `Verify`, `Smoke` и `Integrity` достаточно самого скрипта и приложения. Без `-Archive` сверка с ZIP останется `NOT_RUN`. Если в системе не разрешён запуск неподписанных скриптов, короткая проверка через `Check.cmd` остаётся доступной при разрешении ОС.

Откройте `probe\attempt-…\report.json` и журналы запусков. Отдельные каталоги `1` и `2` содержат по три контрольных вопроса и ответа для каждого языка, ссылки на источник, времена этапов и файлы дополнительной проверки S091. В отчёте проверяется содержательная часть S091. Наблюдение сетевых попыток требует отдельного протокола. Отсутствие подходящей среды окна даёт `BLOCKED`, даже если консольный движок завершил проверку.

### Расширенная проверка и продолжение

После первого прогона сравните SHA-256 `Samgai-source.zip` и распакуйте его в отдельную папку `source`. Проверьте наличие `acceptance.py`, `scripts`, `tests` и `evidence`. Исходники и приложение должны относиться к одному выпуску. Для проверок `Integrity` и `All` предусмотрите место под дополнительную временную копию приложения. Запускайте только один процесс за раз. Для запуска всех поддержанных скриптом автоматических этапов выполните первую команду. Вторая нужна после прерывания либо для повтора неудачных случаев. Используйте те же файлы, папку и режим. Если в распакованной программе появились дополнительные файлы, повторно распакуйте исходный ZIP в чистую папку и укажите её через `-App`.

```powershell
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode All -OutDir .\suite
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode All -OutDir .\suite -Resume
```

Для отдельной стадии замените `All` её названием и задайте новую папку. Команда использует только `runtime\python.exe` из приложения. В длинном прогоне тестовый сценарий берётся из `source`. Отдельный процесс `runtime\python.exe` в изолированном режиме загружает `app.py`, диалог, поиск и Qwen из распакованной программы Windows. Вопросы и критерии остаются в тестовом сценарии. Результат чтения `dialogue_runtime` и контрольные суммы сверяются после каждого прогона. Окно и запуск через `Samgai.exe` проверяются отдельно. Сверяются версии модулей, запечатанные наборы вопросов и SHA-256 синтетических входов. При несовместимости откройте новую папку с согласованным комплектом. При повторе `Smoke` и `Integrity` выполняются заново. В текстовых и речевых протоколах повторяются неудачные и непройденные случаи. Дополнительная проверка расшифровок заново читает каждый шаг, включая взятые из сохранённого протокола. Успешные записи принимаются повторно только при соответствии входов и контрольных сумм.

| Стадия | Покрытие отдельно для RU и KK |
|---|---|
| Smoke | Два запуска EXE с проверкой моделей, учебной базы, диалогов, WAV, переноса и отката |
| Integrity | В отдельной временной копии проверяются отсутствие Qwen, голосов, Vosk и GigaAM по одному, отсутствие и повреждение индекса, затем восстановление |
| Text, Wav | По 84 речевых сценария на каждом уровне. Ещё 13 интерактивных и 3 системных сценария остаются NOT_RUN |
| Regression | 16 дополнительных текстовых сценариев |
| UnseenText, UnseenWav | 16 ранее использованных контрольных сценариев на каждом уровне |
| FreshText, FreshWav | 16 сценариев второй серии `fresh-v2` на каждом уровне |
| V3Text, V3Wav | 16 пар сценариев третьей серии `fresh-v3`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |
| V4Text, V4Wav | 16 пар сценариев четвёртой серии `fresh-v4`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |
| V5Text, V5Wav | 16 пар сценариев пятой серии `fresh-v5`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |
| V6Text, V6Wav | 16 пар сценариев шестой серии `fresh-v6`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |
| V7Text, V7Wav | 16 пар сценариев седьмой серии `fresh-v7`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |
| V8Text, V8Wav | 16 пар сценариев восьмой серии `fresh-v8`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |
| V9Text, V9Wav | 16 пар сценариев девятой серии `fresh-v9`, по 25 реплик на язык, текст и отдельные голоса eSpeak NG |

Файлы `suite\Text.json`, `suite\Wav.json` и одноимённые протоколы других стадий содержат статусы для каждого языка. В папке `source\evidence` находятся входные записи `final-in`, `external` и все наборы от `external-v2` до `external-v9` включительно. Обратное распознавание в этих прогонах выполняет встроенный Whisper Small. Результаты могут отличаться от прогона с отдельной обратной проверкой Whisper Tiny. Расхождение требует прослушивания синтетического ответа.

На каждой WAV-стадии скрипт запускает `scripts/native_entities.py` из проверенных исходников. Для основной серии сверяются 134 ответа на каждом языке, для каждой дополнительной — по 25. В `attempt-…\report.json` поле `inline_status` показывает прежний итог стадии, `supplement` содержит статус и SHA-256 отдельного файла, например `Wav.entities.json`. Оба уровня должны пройти проверку. Если сверка заблокирована, проверьте причину в `supplement.reason` и журнал `Wav.entities.log`. После замены проверяющих скриптов начните в новом каталоге.

Отдельно проверить саму сверку можно на синтетических контрольных данных. Следующая команда не запускает приложение и модели.

```powershell
.\Samgai\runtime\python.exe -IB -X utf8 .\source\tests\test_native_entities.py -v
```

Для проверки девятой серии используйте `V9Text` и `V9Wav`. Серии с первой по восьмую нужны для регрессии. Текст и WAV проверяются отдельными командами. Для повтора добавьте `-Resume` к соответствующей команде. Не объединяйте результаты разных серий.

```powershell
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V3Text -OutDir .\check-v3-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V4Text -OutDir .\check-v4-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V5Text -OutDir .\check-v5-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V6Text -OutDir .\check-v6-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V7Text -OutDir .\check-v7-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V8Text -OutDir .\check-v8-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V9Text -OutDir .\check-v9-text
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V3Wav -OutDir .\check-v3-wav
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V4Wav -OutDir .\check-v4-wav
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V5Wav -OutDir .\check-v5-wav
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V6Wav -OutDir .\check-v6-wav
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V7Wav -OutDir .\check-v7-wav
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V8Wav -OutDir .\check-v8-wav
.\source\scripts\test-installed.ps1 -App .\Samgai -Archive .\Samgai-Windows-x64.zip -Mode V9Wav -OutDir .\check-v9-wav
```

Код PowerShell 0 означает успех запрошенных проверок, 1 — сбой или несоответствие, 2 — блокировку этапа. Смотрите также журнал, особенно при остановке до создания отчёта. Для внутренних процессов `acceptance.py` код 2 на основном наборе ожидаем при 84 PASS и 16 NOT_RUN в каждом языке. Это учитывается только в оценке конкретной стадии. Общий выпуск скрипт не утверждает.

## macOS arm64

В Терминале перейдите в папку с архивом и распакованной `Samgai.app`. До распаковки сравните SHA-256 с доверенной таблицей. После распаковки выполните проверку целостности локальной подписи. При ошибке остановитесь.

```sh
shasum -a 256 Samgai-macOS-arm64.zip
codesign --verify --verbose ./Samgai.app
```

Для двух запусков и сохранения результатов вставьте блок целиком. Заранее откройте Терминал с обычными правами. Путь к новой папке результатов выводится первым. Повтор команды создаёт новую папку.

```sh
(
  set -eu
  run="$(mktemp -d "$HOME/Samgai-test.XXXXXXXX")"
  echo "$run"
  result=0
  for n in 1 2
  do
    if SAMGAI_HOME="$run/profile" SAMGAI_AUDIT=1 ./Samgai.app/Contents/MacOS/Samgai \
         --demo --self-check --samples "$run/samples-$n" >"$run/start-$n.log" 2>&1 &&
       grep -q 'SELF-CHECK OK' "$run/start-$n.log"
    then
      echo "SELF-CHECK OK $n"
      for lang in ru kk
      do
        testfile="$run/samples-$n/$lang/S091.json"
        if [ "$(plutil -extract content_ok raw -o - "$testfile")" != true ]
        then
          echo "S091 content FAIL $lang"
          result=1
        fi
      done
    else
      echo "FAIL $run/start-$n.log"
      result=1
    fi
  done
  exit "$result"
)
```

Доступны `start-1.log`, `start-2.log` и по папке с ответами на каждый запуск. Самопроверка выполняется встроенным движком и моделями приложения. Для продолжения расширенной проверки на машине разработки с подготовленной средой Python запустите из корня исходников следующие команды. Укажите действительный путь к распакованной программе. Это дополнительный режим. В приложении Mac нет отдельного интерпретатора для произвольных скриптов.

```sh
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --output build/native-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --independent --output build/native-regression.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --unseen --output build/native-unseen-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --unseen --wav evidence/external --origin synthetic --asr giga-vosk --output build/native-unseen-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh --output build/native-fresh-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --wav evidence/final-in --origin synthetic --asr giga-vosk --output build/native-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh --wav evidence/external-v2 --origin synthetic --asr giga-vosk --output build/native-fresh.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v3 --output build/native-v3-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v4 --output build/native-v4-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v5 --output build/native-v5-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v6 --output build/native-v6-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v7 --output build/native-v7-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v8 --output build/native-v8-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v9 --output build/native-v9-text.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v3 --wav evidence/external-v3 --origin synthetic --asr giga-vosk --output build/native-v3-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v4 --wav evidence/external-v4 --origin synthetic --asr giga-vosk --output build/native-v4-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v5 --wav evidence/external-v5 --origin synthetic --asr giga-vosk --output build/native-v5-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v6 --wav evidence/external-v6 --origin synthetic --asr giga-vosk --output build/native-v6-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v7 --wav evidence/external-v7 --origin synthetic --asr giga-vosk --output build/native-v7-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v8 --wav evidence/external-v8 --origin synthetic --asr giga-vosk --output build/native-v8-wav.json --resume
.venv/bin/python acceptance.py --installed ../Samgai.app --dialogue installed --fresh-v9 --wav evidence/external-v9 --origin synthetic --asr giga-vosk --output build/native-v9-wav.json --resume
```

На Mac после этих прогонов отдельно сверьте все WAV-протоколы. Для одного прогона оставьте в последней команде только его путь. Например, для основной серии нужен `build/native-wav.json`. Не удаляйте одноимённый каталог с окончанием `.audio`. Для каждой новой сверки создавайте отдельный каталог результатов.

```sh
.venv/bin/python -IB tests/test_native_entities.py -v
(
  set -eu
  run="$(mktemp -d "$HOME/Samgai-review.XXXXXXXX")"
  echo "$run"
  .venv/bin/python -IB scripts/native_entities.py --installed ../Samgai.app --output-dir "$run" \
    build/native-wav.json build/native-unseen-wav.json build/native-fresh.json \
    build/native-v3-wav.json build/native-v4-wav.json build/native-v5-wav.json \
    build/native-v6-wav.json build/native-v7-wav.json build/native-v8-wav.json build/native-v9-wav.json
)
```

### Как читать дополнительный протокол

В обеих системах `acceptance.py` при встроенной обратной расшифровке проверяет факты и отдельно сравнивает последовательность чисел для адреса участка. Отдельная проверка читает именно эту расшифровку Whisper Small и ответ, сверяет SHA-256 комплекта сценариев, файлов входа и выхода, исходных модулей и идентичность диалога. В режиме Windows дополнительно сверяется SHA-256 протокола, полученный сразу после прогона. Для отдельного файла на Mac его можно передать через `--expected-sha256`. Для этой проверки используются только комплектные синтетические записи.

В `*.entities.json` проверены все реплики, в том числе повтор, ответ об источнике и чтение статьи. Из `tests/acceptance_reverse.py` взяты те же правила проверки фактов, чисел и фамилий учебной базы. Отдельно отклоняется появление числа или известной фамилии там, где в ответе их не было. Проверка использует сохранённый текст распознавания, повторного распознавания звука нет. Она не изменяет исходные статусы, не пересчитывает опубликованные результаты и не заменяет контрольного прослушивания человеком.

В поле `summary` указано число **реплик** по языку начала диалога. Код отдельной сверки 0 означает PASS, 1 означает FAIL, 2 означает BLOCKED или ошибку вызова. Несовпадение хеша, неполный или неподходящий протокол блокируют проверку. Сохраняйте оба результата. Итог PASS допускается только при успехе основного и дополнительного этапов. На основном наборе 16 отдельных системных и интерактивных сценариев в этот зачёт не входят.

В 0.2.8 для режима `--installed` по умолчанию выбран диалог из поставки. Флаг `--dialogue installed` явно требует этот режим. Сам проверяющий сценарий находится вне приложения. Он передаёт текст реплик, выбирает язык и условия опыта и проверяет ответы. Диалог, поиск и Qwen работают в отдельном процессе приложения с учебной базой из распакованного пакета. Для проверки дат и ошибок используются временные учебные данные. В режиме WAV тестовый сценарий также передаёт звук в упакованный речевой процесс. Сведения о запущенном процессе и хеши находятся в поле `dialogue_runtime` каждого протокола. Время диалога включает обмен с процессом.

При несовпадении хешей или ошибке процесса остановите проверку и проверьте целостность комплекта. Перехода на диалог из исходников при ошибке нет. Для сравнения разработчик может явно выбрать `--dialogue source` и другой файл вывода. Такой протокол не принимается за проверку установленного приложения. Для более ранних версий 0.2.0–0.2.5 автоматический выбор использует прежний диалог из исходников. Проверки окна и физических устройств выполняются отдельно.

 `scripts/full.py` предназначен для машины подготовки macOS с её структурой каталогов. Он включает и другие проверки, обновляет отчёты и проверяет условия выпуска. Не запускайте его на стойке.

## Окно, живая речь и согласие

1. Закройте технический прогон. Откройте приложение двойным щелчком в Проводнике или Finder. Убедитесь, что окно видно, оно принимает клавиши и повторно открывается после полного завершения. Подключите наушники и микрофон. В учебном режиме войдите в «Для сотрудника», выберите устройства, примените настройки и нажмите «Проверить звук и модели». После сигналов произнесите «Көмек» и «Помощь». Проверьте голоса, номер 123 и отсутствие слышимого окружающим ответа. На тестовом профиле отдельно проверьте отказ в доступе к микрофону, возврат устройства и резервный ввод через F10.
2. В Windows запустите установленную NVDA. Проверьте Tab, Shift+Tab и Enter без мыши. Должны читаться названия элементов, текущий фокус, состояние и полный ответ. В «Чтение и звук» включите режим «Только экранный диктор, без голоса приложения». Проверьте, что ответ слышен один раз, и повторите на обоих языках. Затем верните исходный режим приложения. Не меняйте настройки NVDA. Тест NVDA, просмотр дерева доступности и открытие окна отмечайте по отдельности. На Mac отдельно проверьте VoiceOver в том же режиме приложения. Проверьте чтение инструкций мастера, смену языка и подтверждение сохранения. Если экранный диктор перехватывает цифры или стрелки, выберите нужную кнопку через Tab или навигацию диктора. Для доступа к кнопкам на Mac может потребоваться Option+Tab, а для F-клавиш — Fn. После переключения флажка или ввода текста сначала верните фокус на кнопку вопроса. Результаты проверки горячих клавиш и нажатия кнопок отметьте раздельно.
3. Объясните цель и добровольность до начала испытания. Проверьте самостоятельно и при согласии участника с выключенным монитором, без мыши. **1** выбирает қазақша, **2** — русский. Нажмите пробел и после сигнала спросите «Құлаққапты кім береді?» или «Кто выдаёт наушники?». Ожидается сотрудник учебного зала. Нажмите F6 и проверьте статью 2-1, пункт 1. Запросите кандидатов, прервите ответ, уточните второго, попросите повторить и смените язык. При включённом прерывании голосом «Стоп» или «Тоқта» должно поставить чтение на паузу. Пробел открывает новый вопрос. После F8 должно прозвучать начальное приглашение, а F2 не должно читать прошлый ответ.
4. В учебном режиме предложите добровольному участнику самостоятельно выбрать язык и нажать **0**. Та же клавиша повторяет задание. Перед каждым вопросом участник нажимает пробел и говорит после сигнала. Он уточняет город участка 123, прерывает список и выбирает второго человека, затем меняет язык и спрашивает источник. На четвёртом шаге оценивает удобство. Нажатие **3** подтверждает успех по мнению участника. **4** всегда доступна для отрицательной оценки. **6** завершает без записи. После всех оценок и завершения приглашения **5** выражает согласие на сохранение версии формы, начального языка и четырёх оценок в домашнем каталоге, в `Samgai/accessibility.jsonl`. Не нажимайте её за человека. Отказ участника не означает ошибку продукта. Не сохраняйте личные данные, вопросы или голос. По окончании нажмите F8. Самооценки не удостоверяют факт участия носителя языка, незрячего пользователя или работу микрофона. Оцените путь с физическим звуком и вариант с F10, клавишами 1, 2, F6 и экранным диктором по отдельности.
5. В техническом протоколе укажите SHA-256 архива и сценариев, ОС, CPU, память, класс устройств, язык, название и версию экранного диктора, шаг и статус PASS, FAIL, BLOCKED либо NOT_RUN. Не объединяйте языки и виды испытаний. Запишите холодный запуск и пик памяти группы процессов отдельными измерениями. Для живой речи измеряйте время от конца вопроса до первого содержательного звука, отдельно число замеров, медиану и p95 по каждому языку. Время синтеза файла и сигнал готовности для этого не подходят. Согласуйте результаты с ответственным сотрудником. Проверка учебной базы не разрешает работу с избирателями.

### Сетевая проверка macOS на машине подготовки

До первого запуска распакованного пакета можно применить дополнительный профиль только для тестового процесса и потомков. Подготовьте рабочее дерево и выполните из корня проекта на Mac с поддержкой `sandbox-exec`

```sh
.venv/bin/python scripts/observe.py --isolate -- .venv/bin/python scripts/full.py installed
```

Сначала вызывается /usr/bin/true с запретом сетевых операций. При отказе ОС в `evidence/sockets.json` появится BLOCKED и процесс приложения не стартует. Для отдельного диагностического прогона без этого профиля можно убрать `--isolate`, предварительно сохранив протокол отказа. Выборка открытых сокетов процесса и потомков через libproc и lsof не охватывает короткие попытки, внешние системные службы и уже завершившиеся подключения. Для S091 нужен также независимый протокол попыток, включая WebView. Системные настройки и доступ других программ остаются без изменений.
