@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo Simulation without hardware: host http://127.0.0.1:8080, PCs http://127.0.0.1:8081 ... 8084
"%PY%" -m loramsg.demo
pause
