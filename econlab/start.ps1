param([ValidateRange(1,65535)][int]$Port = 8765, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
# Local health checks must not wait for system proxy auto-detection, which can exceed the timeouts below.
[System.Net.WebRequest]::DefaultWebProxy = [System.Net.GlobalProxySelection]::GetEmptyWebProxy()
function Read-EconLabBootstrap([string]$Endpoint,[int]$Seconds) {
    $request = [System.Net.WebRequest]::Create($Endpoint)
    $request.Proxy = $null
    $request.Timeout = $Seconds * 1000
    $response = $request.GetResponse()
    try {
        # Windows PowerShell 5 may decode a JSON response using an ANSI code page.
        # Decode UTF-8 explicitly so a Chinese data path compares correctly.
        $reader = [System.IO.StreamReader]::new($response.GetResponseStream(),[System.Text.Encoding]::UTF8)
        try { return ($reader.ReadToEnd() | ConvertFrom-Json) }
        finally { $reader.Dispose() }
    } finally { $response.Dispose() }
}
# Locate the Codex desktop bundled CLI when Explorer PATH does not include it.
if (-not $env:ECONLAB_CODEX_BIN -and -not (Get-Command codex.exe -ErrorAction SilentlyContinue)) {
    $desktopBin = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\bin'
    $desktopCli = Get-ChildItem -LiteralPath $desktopBin -Filter codex.exe -Recurse -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($desktopCli) { $env:ECONLAB_CODEX_BIN = $desktopCli.FullName }
}
$appRoot = $PSScriptRoot
$stateRoot = Join-Path $appRoot '.local'
New-Item -ItemType Directory -Path $stateRoot -Force | Out-Null
$url = "http://127.0.0.1:$Port"
$existing = $null
try {
    $existing = Read-EconLabBootstrap "$url/api/bootstrap" 2
} catch {}
if ($existing -and $existing.data_path) {
    if ($existing.data_path -eq $stateRoot) {
        if (-not $NoBrowser) { Start-Process $url }
        Write-Host "EconLab is already running at $url"
        exit 0
    }
    throw "端口 $Port 已被另一份 EconLab 占用，资料目录为 $($existing.data_path)。如需同时运行两份，请通过 -Port 指定其他端口。"
}
# Reject a port owned by another program before starting an application that
# could change saved task states and overwrite the running server's logs.
$portProbe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback,$Port)
$portProbe.Server.ExclusiveAddressUse = $true
try { $portProbe.Start() }
catch { throw "端口 $Port 已被其他程序占用，请通过 -Port 指定其他端口。" }
finally { $portProbe.Stop() }
$pythonPath = Join-Path $appRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCommand) { throw 'Python 3.11+ is required. Install Python, then run this launcher again.' }
    $pythonPath = $pythonCommand.Source
}
& $pythonPath -c "import importlib.util,sys; sys.exit(0 if all(importlib.util.find_spec(x) for x in ('fastapi','uvicorn','multipart','fitz','numpy','scipy','httpx','sympy','lxml')) else 1)"
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Preparing an isolated Python environment for EconLab...'
    if (-not (Test-Path -LiteralPath (Join-Path $appRoot '.venv\Scripts\python.exe'))) {
        & $pythonPath -m venv (Join-Path $appRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Unable to create Python environment.' }
    }
    $pythonPath = Join-Path $appRoot '.venv\Scripts\python.exe'
    & $pythonPath -m pip install -r (Join-Path $appRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. See the message above.' }
}
$serverProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-m','uvicorn','app:app','--host','127.0.0.1','--port',"$Port") -WorkingDirectory $appRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $stateRoot 'server.log') -RedirectStandardError (Join-Path $stateRoot 'server-error.log') -PassThru
$ready = $false
for ($attempt = 0; $attempt -lt 90; $attempt++) {
    if ($serverProcess.HasExited) { throw "EconLab stopped. Read $stateRoot\server-error.log" }
    try {
        $response = Read-EconLabBootstrap "$url/api/bootstrap" 3
        if ($response.data_path -eq $stateRoot) { $ready = $true; break }
    } catch {}
    Start-Sleep -Milliseconds 500
}
if (-not $ready) { throw "Startup timed out. Read $stateRoot\server-error.log" }
@{pid=$serverProcess.Id;port=$Port;root=$appRoot;started=$serverProcess.StartTime.ToUniversalTime().ToString('o')} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $stateRoot 'server.json') -Encoding UTF8
if (-not $NoBrowser) { Start-Process $url }
Write-Host "EconLab is ready: $url"
Write-Host "Data: $stateRoot"
