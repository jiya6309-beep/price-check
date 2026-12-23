@echo off
title PEARLY - install
cd /d "%~dp0"
echo.
echo   Installing PEARLY. This takes 3-5 minutes the first time.
echo.
where py >nul 2>nul
if errorlevel 1 (
  echo   Python is not installed.
  echo   1. Go to python.org/downloads and install Python 3.12
  echo   2. On the first screen tick "Add python.exe to PATH"
  echo   3. Then double-click this file again.
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo   Something went wrong while installing. Check the internet connection and try again.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -c "from pearly import db, settings_files; db.init(); settings_files.create_defaults()"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Start PEARLY.lnk'); $s.TargetPath='%~dp0Start PEARLY.bat'; $s.WorkingDirectory='%~dp0'; $s.Save()"
echo.
echo   Done. A "Start PEARLY" shortcut is now on the desktop.
echo.
pause
