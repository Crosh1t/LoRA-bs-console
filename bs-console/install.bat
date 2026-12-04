@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -r requirements.txt
pip install -r ..\lora-messenger\requirements.txt
echo OK