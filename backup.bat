@echo off
rem Saves a backup of the Aadhya ERP database in data\backups. Double-click it, or run it from Task Scheduler.
rem Options are passed on, e.g.  backup.bat --dir E:\Backups --keep 90
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run start.bat once first.
  if "%~1"=="" pause
  exit /b 1
)
".venv\Scripts\python.exe" -m app.backup %*
set RESULT=%errorlevel%
if not "%RESULT%"=="0" (
  echo.
  echo The backup FAILED. See the message above.
)
rem Double-clicked (no options): keep the window open so the result can be read.
if "%~1"=="" pause
exit /b %RESULT%
