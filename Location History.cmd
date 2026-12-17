@echo off
cd /d "%~dp0"
if exist "data\history.sqlite" (
    start "" ".venv\Scripts\pythonw.exe" main.py "data\history.sqlite" --screen DISPLAY3
) else (
    start "" ".venv\Scripts\pythonw.exe" main.py --screen DISPLAY3
)
