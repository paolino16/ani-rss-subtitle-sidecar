@echo off
powershell.exe -NoProfile -File "%~dp0update.ps1"
if errorlevel 1 pause
