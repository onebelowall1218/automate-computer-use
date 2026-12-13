# One-time setup on Windows: creates env\, installs the requirements and prepares .env.
# Usage (from the project folder):  powershell -ExecutionPolicy Bypass -File setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { throw "Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH' and 'tcl/tk')." }
& python -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE -ne 0) { throw "Need Python 3.10+ with tkinter (the python.org installer includes it)." }

if (-not (Test-Path "env\Scripts\python.exe")) { python -m venv env }
& "env\Scripts\python.exe" -m pip install --upgrade pip
& "env\Scripts\python.exe" -m pip install -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example. Open it and add at least gemini_api_key (free key: https://aistudio.google.com/apikey)."
}
Write-Host "`nSetup done. Next: edit .env, then run  .\run.ps1"
