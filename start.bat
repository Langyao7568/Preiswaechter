@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1

if /i "%~1"=="--whatsapp-installieren" goto whatsapp_installieren

if not exist ".venv\Scripts\python.exe" (
    where py >nul 2>&1
    if errorlevel 1 (
        python -c "import sys; sys.exit(sys.version_info[:2] != (3, 14))" || goto fehler
        python -m venv .venv
    ) else (
        py -3.14 -m venv .venv
    )
    if errorlevel 1 goto fehler
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] != (3, 14))" || goto fehler
".venv\Scripts\python.exe" -c "import bs4, windows_toasts" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto fehler
)

where node.exe >nul 2>&1
if not errorlevel 1 call :whatsapp_installieren

if /i "%~1"=="--vorbereiten" exit /b 0

".venv\Scripts\python.exe" -X utf8 waechter.py %*
exit /b %ERRORLEVEL%

:whatsapp_installieren
where node.exe >nul 2>&1 || goto whatsapp_fehler
if exist "whatsapp\node_modules\@whiskeysockets\baileys\package.json" if exist "whatsapp\node_modules\qrcode-terminal\package.json" exit /b 0
where npm.cmd >nul 2>&1 || goto whatsapp_fehler
call npm.cmd --prefix whatsapp install --no-audit --no-fund
if errorlevel 1 goto whatsapp_fehler
exit /b 0

:whatsapp_fehler
echo WhatsApp-Einrichtung fehlgeschlagen. Bitte Node.js 24, npm und den Internetzugang prüfen. >&2
exit /b 1

:fehler
echo Start fehlgeschlagen. Bitte Python 3.14 und den Internetzugang prüfen. >&2
exit /b 1
