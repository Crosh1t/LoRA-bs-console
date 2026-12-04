@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
set "CFG=%~1"
if "%CFG%"=="" set "CFG=configs\client1.json"
echo Remote PC, config %CFG%. Chat: http://127.0.0.1:8081  (Ctrl+C to stop)
"%PY%" -m loramsg.client --config "%CFG%"
pause
