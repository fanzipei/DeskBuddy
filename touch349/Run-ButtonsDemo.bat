@echo off
cd /d "%~dp0.."
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run setup-pc.ps1 in the DeskBuddy root first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m touch349.pc.app
