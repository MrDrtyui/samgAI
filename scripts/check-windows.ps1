$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\.."
$env:PYTHONUTF8="1"
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:SAMGAI_HOME = Join-Path $env:TEMP ("samgai-"+[guid]::NewGuid())
[Console]::OutputEncoding = $OutputEncoding
$question = "Где участок 123"
foreach ($i in 1..2) {
    $out = $question,"Лазурск","Назови источник" | & .\dist\Samgai\Samgai.exe --demo --console
    if ($LASTEXITCODE -or !($out -match "Облачная") -or !($out -match "запись 1")) {throw "Launch failed"}
}
& .\.venv\Scripts\python.exe audio_test.py
if ($LASTEXITCODE) {throw "Audio failed"}
& .\dist\Samgai\Samgai.exe --demo
