@echo off
setlocal EnableExtensions
cd /d "%~dp0bs-console"
if errorlevel 1 (
  echo [BS Console] Folder bs-console not found next to Start.bat
  pause
  exit /b 1
)

call _ensure_venv.bat
if errorlevel 1 (
  echo [BS Console] Install Python 3.9+ from python.org, tick Add to PATH
  echo [BS Console] On server after copy: delete bs-console\.venv or set BS_PYTHON
  pause
  exit /b 1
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