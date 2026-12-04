@echo off
setlocal EnableExtensions
cd /d "%~dp0bs-console"
chcp 65001 >nul
set PYTHONUTF8=1

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY where py >nul 2>&1 && set "PY=py -3"
if not defined PY set "PY=python"

if not exist ".venv\Scripts\python.exe" (
  echo [BS Console] Создание виртуального окружения…
  %PY% -m venv .venv
  set "PY=.venv\Scripts\python.exe"
)

echo [BS Console] Установка зависимостей (при необходимости)…
"%PY%" -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo Ошибка pip install. Проверьте интернет и Python 3.9+.
  pause
  exit /b 1
)

set "PYTHONPATH=%CD%\vendor;%CD%"
if exist "..\lora-messenger" set "PYTHONPATH=%PYTHONPATH%;%CD%\..\lora-messenger"

if not exist "configs\console.json" (
  if exist "configs\console.example.json" copy /Y "configs\console.example.json" "configs\console.json" >nul
)

set "WEBPORT=8090"
for /f "delims=" %%P in ('"%PY%" -c "import json;from pathlib import Path;p=Path('configs/console.json');print(json.loads(p.read_text(encoding='utf-8')).get('web',{}).get('port',8090)) if p.is_file() else 8090"') do set "WEBPORT=%%P"

echo [BS Console] Запуск http://127.0.0.1:%WEBPORT%/
start "" "http://127.0.0.1:%WEBPORT%/"
"%PY%" -m bsconsole --config configs\console.json
set "ERR=%ERRORLEVEL%"
if not "%ERR%"=="0" pause
exit /b %ERR%