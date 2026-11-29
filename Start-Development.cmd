@echo off
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Development.ps1" %*
set "OAK_EXIT=%ERRORLEVEL%"
if not "%OAK_EXIT%"=="0" pause
exit /b %OAK_EXIT%
