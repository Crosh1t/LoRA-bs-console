@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
rem Installs dependencies into .venv next to this file.
rem Offline PC: put wheels into the "wheels" folder (see README), then run this file.
set "BASEPY="
where py >nul 2>nul && set "BASEPY=py -3"
if not defined BASEPY where python >nul 2>nul && set "BASEPY=python"
if not defined BASEPY (
  echo [X] Python not found. Install Python 3.9+ from https://www.python.org/downloads/
  echo     and tick "Add python.exe to PATH" in the installer.
  pause
  exit /b 1
)
%BASEPY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" || (
  echo [X] Python 3.9 or newer is required.
  %BASEPY% --version
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  %BASEPY% -m venv .venv || (echo [X] Could not create .venv & pause & exit /b 1)
)
if exist "wheels\" (
  echo Offline install from the wheels folder...
  ".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels -r requirements.txt
) else (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
if errorlevel 1 (
  echo [X] pip failed. No internet? See README: offline install with the wheels folder.
  pause
  exit /b 1
)
echo.
echo [OK] Installed. Next: diag.bat ports
pause
