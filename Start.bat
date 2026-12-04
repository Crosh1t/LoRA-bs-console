@echo off
setlocal EnableExtensions
cd /d "%~dp0bs-console"
if errorlevel 1 (
  echo [BS Console] Folder bs-console not found next to Start.bat
  pause
  exit /b 1
)

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY where py >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY (
  echo [BS Console] Install Python 3.9+ from python.org, tick Add to PATH
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [BS Console] Creating virtual environment...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo [BS Console] venv failed
    pause
    exit /b 1
  )
  set "PY=.venv\Scripts\python.exe"
)

echo [BS Console] Installing dependencies if needed...
"%PY%" -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo [BS Console] pip install failed. Check network and Python 3.9+
  pause
  exit /b 1
)

set "PYTHONPATH=%CD%\vendor;%CD%"
if exist "..\lora-messenger" set "PYTHONPATH=%PYTHONPATH%;%CD%\..\lora-messenger"

if not exist "configs\console.json" (
  if exist "configs\console.example.json" copy /Y "configs\console.example.json" "configs\console.json" >nul
)

set "WEBPORT=8090"
echo [BS Console] Opening http://127.0.0.1:%WEBPORT%/
start "" "http://127.0.0.1:%WEBPORT%/"
"%PY%" -m bsconsole --config configs\console.json
set "ERR=%ERRORLEVEL%"
if not "%ERR%"=="0" pause
exit /b %ERR%