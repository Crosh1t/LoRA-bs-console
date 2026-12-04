@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo LoRa-мессенджер: выбор роли и запуск чата
echo Откроется http://127.0.0.1:8080/ — «Создать сервер» или «Подключиться к серверу»
if "%~1"=="--auto" (
  "%PY%" -m loramsg --auto %*
) else if "%~1"=="--no-browser" (
  "%PY%" -m loramsg --no-browser %*
) else (
  "%PY%" -m loramsg %*
)
pause