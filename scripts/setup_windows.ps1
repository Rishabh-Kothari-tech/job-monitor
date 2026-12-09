# One-time setup on Windows. Run from the repo folder:
#   powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv } else { python -m venv .venv }
$Py = Join-Path $Root ".venv\Scripts\python.exe"

& $Py -m pip install --upgrade pip
& $Py -m pip install -r requirements-local.txt
# Edge is already on Windows and is used by default (browser_channel: msedge).
# Chromium is installed as a fallback in case Edge can't be launched.
& $Py -m playwright install chromium

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env - open it and fill in TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID." -ForegroundColor Yellow
}
Write-Host "Setup done. Next: .venv\Scripts\python.exe main.py test-telegram" -ForegroundColor Green
