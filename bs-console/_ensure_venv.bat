@echo off
rem Ensures .venv exists and PY points to a working python.exe.
rem Optional: BS_PYTHON env (python.exe path or "py -3") for venv creation.
rem Optional: configs\python.cmd (one ASCII line) for venv creation only.
set "BASEPY="
if defined BS_PYTHON set "BASEPY=%BS_PYTHON%"
if not defined BASEPY if exist "configs\python.cmd" (
  for /f "usebackq tokens=* delims=" %%P in ("configs\python.cmd") do (
    set "BASEPY=%%P"
    goto :_ev_base_done
  )
)
:_ev_base_done
if not defined BASEPY where py >nul 2>&1 && set "BASEPY=py -3"
if not defined BASEPY where python >nul 2>&1 && set "BASEPY=python"
if not defined BASEPY exit /b 1

set "PY="
if not exist ".venv\Scripts\python.exe" goto :_ev_create
set "PY=.venv\Scripts\python.exe"
"%PY%" -V >nul 2>&1
if not errorlevel 1 goto :_ev_ok
echo [BS Console] .venv Python not found - copied from another PC? Recreating...
rmdir /s /q .venv 2>nul
set "PY="
goto :_ev_create

:_ev_create
echo [BS Console] Creating virtual environment...
%BASEPY% -m venv .venv
if errorlevel 1 exit /b 1
set "PY=.venv\Scripts\python.exe"
"%PY%" -V >nul 2>&1
if errorlevel 1 exit /b 1

:_ev_ok
exit /b 0