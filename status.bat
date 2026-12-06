@echo off
setlocal DisableDelayedExpansion
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0waechter_steuerung.py" status
    exit /b
)
where py.exe >nul 2>&1
if errorlevel 1 (
    python.exe -X utf8 "%~dp0waechter_steuerung.py" status
) else (
    py.exe -3.14 -X utf8 "%~dp0waechter_steuerung.py" status
)
exit /b %errorlevel%
