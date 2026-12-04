@echo off
setlocal EnableExtensions
cd /d "%~dp0"
call "%~dp0_ensure_venv.bat"
if errorlevel 1 (
  echo [BS Console] Install Python 3.9+ from python.org, tick Add to PATH
  pause
  exit /b 1
)
"%PY%" -m pip install -r requirements.txt
if exist "..\lora-messenger\requirements.txt" (
  "%PY%" -m pip install -r ..\lora-messenger\requirements.txt
)
echo OK - run run.bat or Start.bat from repo root