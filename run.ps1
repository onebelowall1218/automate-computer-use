# Starts the API server (port 8000) and the side console. Stop both with Ctrl+C in this window.
# Usage:  .\run.ps1            normal
#         .\run.ps1 -Demo      outline each target in green before the click
param([switch]$Demo, [int]$Port = 8000)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = "env\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Run .\setup.ps1 first." }
if (-not (Test-Path ".env")) { throw ".env is missing. Run .\setup.ps1 and add your API key." }
if ($Demo) { $env:DEMO_MODE = "1" }

$server = Start-Process $python -ArgumentList "-m", "uvicorn", "app.main:app", "--port", $Port -PassThru -NoNewWindow
try {
    for ($i = 0; $i -lt 30; $i++) {
        try { if ((Invoke-RestMethod "http://127.0.0.1:$Port/health").status -eq "running") { break } } catch { Start-Sleep 1 }
    }
    Write-Host "Server ready at http://127.0.0.1:$Port/docs. Type a task in the console window."
    & $python -m app.console --api-url "http://127.0.0.1:$Port"
} finally {
    Stop-Process -Id $server.Id -ErrorAction SilentlyContinue
}
