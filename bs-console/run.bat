@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat 2>nul
set PYTHONPATH=%CD%;%CD%\..\lora-messenger
if not exist configs\console.json copy configs\console.example.json configs\console.json
python -m bsconsole --config configs\console.json %*