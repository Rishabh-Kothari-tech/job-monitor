# One local monitoring pass: the `local` runner (Naukri), deduplicated against GitHub's state branch.
# Task Scheduler calls this every 2 hours. Output goes to logs\jobmon.log.
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Virtual env not found. Run scripts\setup_windows.ps1 first."
    exit 1
}
$env:PYTHONIOENCODING = "utf-8"
& $Py main.py run --runner local --sync-github-state
exit $LASTEXITCODE
