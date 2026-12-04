@echo off
setlocal EnableExtensions
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1

call "%~dp0_ensure_venv.bat"
if errorlevel 1 (
  echo [BS Console] Install Python 3.9+ from python.org, tick Add to PATH
  pause
  exit /b 1
)

"%PY%" -m pip install -q -r requirements.txt
set "PYTHONPATH=%CD%\vendor;%CD%"
if exist "..\lora-messenger" set "PYTHONPATH=%PYTHONPATH%;%CD%\..\lora-messenger"

if not exist configs\console.json copy /Y configs\console.example.json configs\console.json >nul
"%PY%" -m bsconsole --config configs\console.json %*