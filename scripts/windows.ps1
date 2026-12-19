# Build machine: CPython 3.12 x64 launcher, Go and LLVM (clang, lld-link).
# Standard user. No firewall changes, elevation or global package installation.
[CmdletBinding()]
param([switch]$Offline, [switch]$Partial, [switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $OutputEncoding
function Invoke-SamgaiTool([string]$Tool, [string[]]$Parameters) {
    & $Tool @Parameters
    if ($LASTEXITCODE -ne 0) { throw "$Tool failed ($LASTEXITCODE)" }
}
function Invoke-SamgaiPython([string[]]$Parameters) {
    Invoke-SamgaiTool 'py' (@('-3.12-64','-X','utf8','-B') + $Parameters)
}
$dest = Join-Path $PWD 'build\windows\Samgai'
$flags = @()
if ($Partial) { $flags += '--partial' }
if (-not $CheckOnly) {
    New-Item -ItemType Directory -Path 'build\pe' -Force | Out-Null
    Invoke-SamgaiTool 'go' @('build','-trimpath','-ldflags','-H=windowsgui -s -w','-o','build\pe\Samgai.exe','native\launch.go')
    Invoke-SamgaiTool 'clang' @('-O2','-ffreestanding','-fno-stack-protector','--target=x86_64-pc-windows-msvc','-c','native\win_route.c','-o','build\pe\route.obj')
    $symbols = @{
        kernel32 = @('GetStdHandle','ReadFile','WriteFile','ExitProcess')
        msvcrt = @('exp','memcpy')
        ggml = @('ggml_backend_load_all_from_path')
        llama = @(Get-Content 'native\win_route.c' | ForEach-Object { if ($_ -match '^API .*(llama_[a-z_]+)\(') { $Matches[1] } })
    }
    $libs = @()
    foreach ($lib in $symbols.Keys) {
        $file = "build\pe\$lib"
        Set-Content -Encoding ASCII -LiteralPath "$file.def" -Value (@("LIBRARY $lib.dll","EXPORTS") + $symbols[$lib])
        Invoke-SamgaiTool 'lld-link' @('/lib','/machine:x64',"/def:$file.def","/out:$file.lib")
        $libs += "$file.lib"
    }
    Invoke-SamgaiTool 'lld-link' (@('/machine:x64','/entry:start','/subsystem:console','/nodefaultlib','build\pe\route.obj') + $libs + @('/out:build\pe\route.exe'))
    if (-not $Offline) { $flags += '--download' }
    # The source directory requires the matching models/ from the model kit.
    Invoke-SamgaiPython (@('scripts\windows_package.py','--native-index') + $flags)
} else {
    Invoke-SamgaiPython (@('scripts\windows_package.py','--check',$dest) + $flags)
}
$env:SAMGAI_HOME = Join-Path $env:TEMP ("samgai-" + [guid]::NewGuid())
$env:HF_HUB_OFFLINE = '1'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$python = Join-Path $dest 'runtime\python.exe'
$validate = 'import app,webview,sqlite3; sqlite3.connect(":memory:").execute("create virtual table idx using fts5(t)")'
if (-not $Partial) { $validate += ';import av,ctranslate2,giga,numpy,piper_tts,sounddevice,faster_whisper,onnxruntime,tokenizers' }
# Python source is read from a file, avoiding PowerShell 5.1 command-line quote stripping.
$probe = Join-Path $PWD 'build\imports.py'
Set-Content -Encoding ASCII -LiteralPath $probe -Value $validate
Invoke-SamgaiTool $python @('-IB','-X','utf8',$probe)
$mode = '--self-check'
if ($Partial) { $mode = '--probe' }
foreach ($attempt in 1..2) {
    $process = Start-Process -FilePath (Join-Path $dest 'Samgai.exe') -ArgumentList @('--demo',$mode) -PassThru -Wait
    if ($process.ExitCode -ne 0) { throw "Samgai startup $attempt failed ($($process.ExitCode))" }
}
if ($Partial) { throw 'Partial package tested. Full acceptance remains blocked.' }
Invoke-SamgaiPython @('scripts\windows_package.py','--check',$dest,'--zip')
