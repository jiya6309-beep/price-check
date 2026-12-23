@echo off
title PEARLY - keep this window open
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo   Please double-click "Install PEARLY.bat" first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pearly
pause
