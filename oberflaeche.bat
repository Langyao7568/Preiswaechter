@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    call "%~dp0start.bat" --vorbereiten
    if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -X utf8 waechter_steuerung.py oberflaeche
if errorlevel 1 (
    pause
    exit /b 1
)
exit /b 0
