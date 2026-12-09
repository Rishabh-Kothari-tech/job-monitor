@echo off
setlocal
cd /d "%~dp0"
title Job Monitor - first run
echo === Job Monitor: setup + one dry run (no alerts are sent) ===
echo.
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -c "import sys; print('Python', sys.version.split()[0]); sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo Python 3.10 or newer is needed. Install it from python.org, then run this again.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PY% -m venv .venv
  if errorlevel 1 ( echo Could not create .venv & pause & exit /b 1 )
)
echo Installing packages (first time takes a minute or two)...
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements-local.txt -q
if errorlevel 1 ( echo Package install failed - see messages above. & pause & exit /b 1 )
if not exist ".env" copy ".env.example" ".env" >nul
echo.
echo === Checking company boards, LinkedIn, Indeed and Naukri (about 5-8 minutes) ===
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" main.py run --source ats,linkedin,indeed,naukri --dry-run --show-scores
echo.
echo ============================================================
echo  Done. Full results are in logs\jobmon.log
echo  You can close this window and tell Claude it finished.
echo ============================================================
pause
