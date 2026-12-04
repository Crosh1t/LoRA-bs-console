@echo off
setlocal
cd /d "%~dp0"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY where py >nul 2>&1 && set "PY=py -3"
if not defined PY set "PY=python"
if not exist .venv\Scripts\python.exe %PY% -m venv .venv
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install -r requirements.txt
echo OK — запуск: run.bat или из корня репозитория Start.bat