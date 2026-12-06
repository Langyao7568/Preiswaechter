@echo off
setlocal
cd /d "%~dp0" || exit /b 1

call "%~dp0start.bat" --whatsapp-installieren
if errorlevel 1 goto ende
chcp 65001 >nul
mode con: cols=100 lines=45 >nul 2>&1
node.exe whatsapp\send.js --koppeln

:ende
set "status=%ERRORLEVEL%"
pause
exit /b %status%
