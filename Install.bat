@echo off
REM Double-click on Windows. Runs the PowerShell installer.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\install.ps1"
pause
