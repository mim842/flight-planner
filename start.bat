@echo off
rem Starts the flight planner. The first run sets it up, which takes a minute or two.
setlocal
cd /d "%~dp0"
if exist ".venv\ready" goto run

echo Setting up for the first time. This takes a minute or two.
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv 2>nul || py -3 -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo Python 3.11 or newer is needed. Get it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" while installing. Then run this again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo.
  echo Setting up failed. Check your internet connection and run this again.
  pause
  exit /b 1
)
echo ready> ".venv\ready"

:run
rem "localhost" keeps the page, and the keys in your .env file, on this computer only.
".venv\Scripts\python.exe" -m streamlit run app.py --server.address localhost
if errorlevel 1 pause
