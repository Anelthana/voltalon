@echo off
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>nul
if errorlevel 1 goto sanspython
"%PY%" -c "import fastapi, uvicorn, numpy, pandas, scipy, requests, tzdata" 2>nul
if not errorlevel 1 goto go
echo First launch: installing, a few minutes... / Premiere utilisation : installation, quelques minutes...
if not exist ".venv\Scripts\python.exe" python -m venv .venv
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto echec
:go
"%PY%" -m voltalon %*
if errorlevel 1 pause
exit /b
:sanspython
echo Python 3.11 or newer is required: https://www.python.org/downloads/
echo During installation, tick "Add python.exe to PATH".
echo.
echo Python 3.11 ou plus recent est necessaire. Pendant l'installation, coche "Add python.exe to PATH".
pause
exit /b 1
:echec
echo Installation failed. Check your Internet connection, then try again.
echo L'installation a echoue. Verifie la connexion Internet, puis relance.
pause
exit /b 1
