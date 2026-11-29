# RUGSTAT on Windows (PowerShell). Usage:  .\ops\windows\run.ps1 [setup|run|test|status|dashboard]
param([string]$cmd = "run")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
if ($cmd -eq "setup") {
    py -3.11 -m venv .venv
    .\.venv\Scripts\python -m pip install --upgrade pip
    .\.venv\Scripts\pip install -r requirements.txt
    if (-not (Test-Path .env)) { Copy-Item .env.example .env }
    Write-Host "Setup done. Edit .env, then: .\ops\windows\run.ps1 run"
}
elseif ($cmd -eq "test") { .\.venv\Scripts\python -m pytest -q }
elseif ($cmd -eq "status") { .\.venv\Scripts\python -m rugstat status }
# Dashboard listens on 127.0.0.1:8790 unless RUGSTAT_DASHBOARD_PORT or config dashboard.port says otherwise.
elseif ($cmd -eq "dashboard") { .\.venv\Scripts\python -m rugstat dashboard }
else {
    # Keep the PC awake while collecting:  powercfg /change standby-timeout-ac 0
    .\.venv\Scripts\python -m rugstat run-all
}
