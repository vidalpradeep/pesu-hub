@echo off
title PESU Hub - made by Vidal Pradeep
cd /d "%~dp0"

rem Easiest option: if the ready-made exe exists, just run that.
if exist "..\dist\PESU Hub.exe" (
  start "" "..\dist\PESU Hub.exe"
  exit /b
)

rem Otherwise run from source. The Python environment lives outside OneDrive so syncing can't break it.
set "VENV=%LOCALAPPDATA%\PESU-Hub\venv"
if not exist "%VENV%\Scripts\python.exe" (
  echo First run: setting things up, this takes about a minute...
  py -m venv "%VENV%" || python -m venv "%VENV%"
)
rem (Re)install anything missing, e.g. if a previous setup was interrupted.
"%VENV%\Scripts\python.exe" -c "import flask, requests, bs4, keyring" 2>nul || (
  echo Installing the parts PESU Hub needs...
  "%VENV%\Scripts\python.exe" -m pip install -q -r requirements.txt
)
"%VENV%\Scripts\python.exe" -m pesuhub
pause
