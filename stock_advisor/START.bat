@echo off
setlocal
title Stock Advisor
cd /d "%~dp0"
if exist ".venv\ready.txt" goto run

call :findpython
if defined PY goto install
echo Python was not found. Installing it now...
winget install -e --id Python.Python.3.13 --scope user --accept-package-agreements --accept-source-agreements
call :findpython
if defined PY goto install
echo.
echo Python could not be installed automatically.
echo Get it from https://www.python.org/downloads/ and then double-click START.bat again.
goto stop

:install
echo First start: downloading what the app needs. This takes a few minutes.
%PY% -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
echo ok> ".venv\ready.txt"

:run
echo Starting Stock Advisor. Keep this window open while you use the app.
".venv\Scripts\python.exe" main.py %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo Something went wrong. Please send a screenshot of this window.
:stop
pause
exit /b 1

:findpython
set "PY="
for %%V in (3.13 3.12 3.14 3.11) do if not defined PY py -%%V -c "import venv" >nul 2>nul && set "PY=py -%%V"
if defined PY exit /b 0
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined PY exit /b 0
python -c "import sys,venv; sys.exit(sys.version_info < (3,11))" >nul 2>nul && set "PY=python"
exit /b 0
