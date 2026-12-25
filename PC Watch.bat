@echo off
rem Starts the monitor without a console window and opens the dashboard.
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3 from python.org, then try again.
  pause
  exit /b 1
)
start "" pythonw "%~dp0server.py"
