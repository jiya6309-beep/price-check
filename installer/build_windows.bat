@echo off
REM Builds "PEARLY Setup <version>.exe" on the developer's Windows PC.
REM Needs: internet (once), Inno Setup 6 installed, keys made with tools\make_keys.py
setlocal
cd /d "%~dp0"
set /p VER=<..\VERSION
set PYVER=3.12.10
if not exist ..\pearly\update_key.pub (echo Run "python tools\make_keys.py" first. & exit /b 1)

echo [1/5] Clean build folder
rmdir /s /q build 2>nul
mkdir build\python build\app build\seed\settings build\seed\templates

echo [2/5] Python %PYVER% (embeddable, private to PEARLY)
powershell -NoProfile -Command "Invoke-WebRequest https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-embed-amd64.zip -OutFile build\py.zip; Expand-Archive build\py.zip build\python; Invoke-WebRequest https://bootstrap.pypa.io/get-pip.py -OutFile build\get-pip.py" || exit /b 1
powershell -NoProfile -Command "(Get-Content build\python\python312._pth) -replace '#import site','import site' | Set-Content build\python\python312._pth"
build\python\python.exe build\get-pip.py --no-warn-script-location || exit /b 1

echo [3/5] Libraries
build\python\python.exe -m pip install --no-warn-script-location -r ..\requirements.txt || exit /b 1

echo [4/5] PEARLY program and first-install settings
xcopy /e /i /q ..\pearly build\app\pearly >nul
copy ..\VERSION build\app\ >nul
copy ..\requirements.txt build\app\ >nul
echo %VER%> build\current.txt
if exist ..\settings\*.xlsx copy ..\settings\*.xlsx build\seed\settings\ >nul
if exist ..\templates_xlsx\MASTER.xlsx copy ..\templates_xlsx\MASTER.xlsx build\seed\templates\ >nul

echo [5/5] Installer
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" /DVer=%VER% PEARLY.iss || exit /b 1
echo.
echo Done: dist\PEARLY Setup %VER%.exe
