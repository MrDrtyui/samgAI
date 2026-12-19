#requires -Version 5.1
# Windows x64. All model assets and DLLs are local. No Python or build tools.
[CmdletBinding()]
param([switch]$Pause)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2
$utf8 = [System.Text.UTF8Encoding]::new($false, $true)

function Test-SamgaiFiles([string]$Root, [string]$Table) {
    $seen = @{}
    foreach ($row in [IO.File]::ReadAllLines($Table, $utf8)) {
        $entry = [regex]::Match($row, '^([0-9a-fA-F]{64})  ((?:windows-cpu|llm|giga)/[A-Za-z0-9][A-Za-z0-9._-]*)$')
        if (-not $entry.Success) {
            throw 'SHA-256 тізімі қате / Ошибка списка SHA-256'
        }
        $expected = $entry.Groups[1].Value
        $name = $entry.Groups[2].Value
        if ($seen.ContainsKey($name)) { throw "Қайталанған файл / Дубликат $name" }
        $path = Join-Path $Root $name
        $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
        if ($actual -ne $expected) { throw "SHA-256 $name" }
        $seen[$name] = $actual
    }
    foreach ($name in @('llm/chat.json', 'llm/qwen3-4b.gguf', 'windows-cpu/route.exe',
                         'giga/model.int8.onnx', 'giga/tokens.txt', 'giga/LICENSE',
                         'windows-cpu/ggml.dll', 'windows-cpu/ggml-base.dll', 'windows-cpu/llama.dll',
                         'windows-cpu/ggml-cpu-x64.dll', 'windows-cpu/libomp.dll')) {
        if (-not $seen.ContainsKey($name)) { throw "Тізімде жоқ / Нет в списке $name" }
    }
    if ($seen['llm/qwen3-4b.gguf'] -ne '3e4cb14174460404e7a233e531675303b2fbf7749c02f91864fe311ab6344e4f') {
        throw 'Qwen3-4B SHA-256'
    }
    # The native backend discovers CPU DLLs in its working directory.
    foreach ($file in Get-ChildItem -LiteralPath (Join-Path $Root 'windows-cpu') -File -Force) {
        if ($file.Extension -in @('.dll', '.exe') -and -not $seen.ContainsKey('windows-cpu/' + $file.Name)) {
            throw "Тексерілмеген файл / Непроверенный файл $($file.Name)"
        }
    }
    Write-Host "SHA-256 OK · $($seen.Count) файл / файлов"
}

function Write-SamgaiPacket([IO.Stream]$Stream, [string]$Text) {
    # native/win_route.c consumes byte lengths, a single LF, then UTF-8 without BOM.
    $payload = $utf8.GetBytes($Text)
    if ($payload.Length -lt 1 -or $payload.Length -gt 16384) { throw 'Packet size' }
    $length = $payload.Length.ToString([Globalization.CultureInfo]::InvariantCulture)
    $header = [Text.Encoding]::ASCII.GetBytes($length + "`n")
    $Stream.Write($header, 0, $header.Length)
    $Stream.Write($payload, 0, $payload.Length)
}

function Invoke-SamgaiModel([string]$Folder, [byte[]]$Bytes) {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.WorkingDirectory = $Folder
    $start.FileName = Join-Path $Folder 'route.exe'
    $start.Arguments = '../llm/qwen3-4b.gguf ABCDEFGHI'
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $start.StandardOutputEncoding = [Text.Encoding]::ASCII
    $proc = [Diagnostics.Process]::new()
    $proc.StartInfo = $start
    $started = $false
    try {
        # On .NET Framework the stdin StreamWriter can auto-flush an encoding
        # preamble before even the first BaseStream write. Prevent that at startup.
        $restore = $null
        try {
            if ($start.PSObject.Properties['StandardInputEncoding']) {
                $start.StandardInputEncoding = $utf8
            } elseif ([Console]::InputEncoding.GetPreamble().Length -gt 0) {
                $restore = [Console]::InputEncoding
                [Console]::InputEncoding = $utf8
            }
            $started = $proc.Start()
        } finally {
            if ($null -ne $restore) { [Console]::InputEncoding = $restore }
        }
        if (-not $started) { throw 'route.exe' }
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        $pipe = $proc.StandardInput.BaseStream
        $pipe.Write($Bytes, 0, $Bytes.Length)
        $pipe.Flush()
        $proc.StandardInput.Close()
        if (-not $proc.WaitForExit(240000)) { throw 'Уақыт аяқталды / Таймаут route.exe' }
        $result = $stdout.GetAwaiter().GetResult()
        $null = $stderr.GetAwaiter().GetResult()
        if ($proc.ExitCode -ne 0) { throw "route.exe · $($proc.ExitCode)" }
        return $result
    } finally {
        if ($started -and -not $proc.HasExited) { $proc.Kill() }
        $proc.Dispose()
    }
}

$status = 1
try {
    Write-Host 'Qwen3-4B моделін тексеру / Проверка модели Qwen3-4B'
    $root = Join-Path $PSScriptRoot 'models'
    Test-SamgaiFiles $root (Join-Path $PSScriptRoot 'model-windows.sha256')
    $config = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText((Join-Path $root 'llm/chat.json'), $utf8))
    if ($config.tools.B -cne 'find_precinct' -or $config.tools.C -cne 'list_candidates') {
        throw 'llm/chat.json'
    }
    $ru = 'На какой улице расположен избирательный участок сорок пять?'
    $kk = 'Осы сайлауда қандай кандидаттар тіркелді?'
    Write-Host "RU · $ru"
    Write-Host "KK · $kk"
    $wire = [IO.MemoryStream]::new()
    try {
        Write-SamgaiPacket $wire $config.prefix
        foreach ($question in @($ru, $kk)) {
            Write-SamgaiPacket $wire ('{"previous": "", "question": "' + $question + '"}' + $config.suffix)
        }
        $reply = Invoke-SamgaiModel (Join-Path $root 'windows-cpu') ($wire.ToArray())
    } finally {
        $wire.Dispose()
    }
    # Native output consists of exactly two ASCII records with six decimals.
    $actions = [regex]::Match($reply, '\AB (0\.[0-9]{6}|1\.000000)\r?\nC (0\.[0-9]{6}|1\.000000)\r?\n\z')
    if (-not $actions.Success) {
        throw "Күтілетін жауап / Ожидались B, C. route.exe · $reply"
    }
    Write-Host "RU · B $($actions.Groups[1].Value) → find_precinct"
    Write-Host "KK · C $($actions.Groups[2].Value) → list_candidates"
    Write-Host 'Qwen3 · 2/2 OK · Тексеру сәтті өтті / Проверка пройдена'
    $status = 0
} catch {
    Write-Host "Тексеру қатесі / Ошибка проверки · $($_.Exception.Message)"
}
if ($Pause) { $null = Read-Host 'Enter' }
exit $status
