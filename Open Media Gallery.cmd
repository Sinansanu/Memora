@echo off
setlocal
cd /d "%~dp0"
python server.py
if errorlevel 1 (
  echo.
  echo Media Gallery could not start.
  echo Make sure Python is installed and available as "python".
  pause
)
