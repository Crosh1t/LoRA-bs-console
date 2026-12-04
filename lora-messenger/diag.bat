@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
rem Examples:
rem   diag.bat ports
rem   diag.bat serial --port COM3 --loopback
rem   diag.bat serial --port COM3 --listen 300 --reply OK
rem   diag.bat server --config configs\host.json
rem   diag.bat server --config configs\host.json --client 1 --send-text Hello --listen 60
rem   diag.bat config configs\host.json configs\client1.json
if "%~1"=="" (
  "%PY%" -m loramsg.diag --help
) else (
  "%PY%" -m loramsg.diag %*
)
pause
