@echo off
rem Aadhya ERP for Windows: double-click to start. The first start installs what it needs (needs internet once).
setlocal
cd /d "%~dp0"
title Aadhya ERP

if exist ".venv\Scripts\python.exe" goto check

echo Setting up Aadhya ERP for the first time. This takes a few minutes...
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -m venv .venv
) else (
  python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo Python was not found. Install Python 3.12 from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup, then run this file again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Installing failed. Check the internet connection and run this file again.
  rmdir /s /q .venv
  pause
  exit /b 1
)

:check
rem Checks the PostgreSQL database. On the very first start it creates it (asks once for the postgres password).
".venv\Scripts\python.exe" -m app.setup_db
if errorlevel 1 (
  echo.
  echo Aadhya ERP was not started. Fix the problem described above, then run this file again.
  pause
  exit /b 1
)

echo.
echo Aadhya ERP is running. Keep this window open.
echo   On this computer:           http://localhost:8000
echo   Other computers and phones: http://THIS-PC-IP:8000   (find the IP with: ipconfig)
echo Close this window to stop the app.
echo.
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 4; Start-Process 'http://localhost:8000'"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
