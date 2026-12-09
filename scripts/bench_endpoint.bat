@echo off
setlocal
cd /d "%~dp0\.."
set "PY="
if exist "bs-console\.venv\Scripts\python.exe" set "PY=bs-console\.venv\Scripts\python.exe"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Установите Python 3 и pyserial, либо выполните bs-console\install.bat
  exit /b 1
)
if "%~1"=="" (
  echo Использование: bench_endpoint.bat ^<echo^|chat^|line_test_helper^> [COM-порт] [скорость]
  echo   set BENCH_SERIAL_PORT=COM4
  echo   set BENCH_SERIAL_BAUD=9600
  exit /b 1
)
set "MODE=%~1"
set "PORT=%~2"
set "BAUD=%~3"
if not defined PORT if defined BENCH_SERIAL_PORT set "PORT=%BENCH_SERIAL_PORT%"
if not defined PORT set "PORT=COM3"
if not defined BAUD if defined BENCH_SERIAL_BAUD set "BAUD=%BENCH_SERIAL_BAUD%"
if not defined BAUD set "BAUD=9600"
"%PY%" scripts\bench_endpoint.py %MODE% --port %PORT% --baud %BAUD%
endlocal