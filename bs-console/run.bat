@echo off
setlocal EnableExtensions
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY where py >nul 2>&1 && set "PY=py -3"
if not defined PY set "PY=python"

if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv
  set "PY=.venv\Scripts\python.exe"
)

"%PY%" -m pip install -q -r requirements.txt
set "PYTHONPATH=%CD%\vendor;%CD%"
if exist "..\lora-messenger" set "PYTHONPATH=%PYTHONPATH%;%CD%\..\lora-messenger"

if not exist configs\console.json copy /Y configs\console.example.json configs\console.json >nul
"%PY%" -m bsconsole --config configs\console.json %*