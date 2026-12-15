@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop.ps1"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\stop-native-qq.ps1"
exit /b %errorlevel%
