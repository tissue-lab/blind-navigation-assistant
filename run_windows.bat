@echo off
cd /d "%~dp0"
echo ==== ARIADNE blind navigation - starting ====

where py >nul 2>nul
if errorlevel 1 (
  where python >nul 2>nul
  if errorlevel 1 (
    echo.
    echo Python is not installed. Install Python 3.11+ from https://www.python.org/downloads/
    echo IMPORTANT: tick "Add Python to PATH" on the first screen, then run this file again.
    pause
    exit /b 1
  )
  set PY=python
) else (
  set PY=py -3.11
)

if not exist app.py (
  echo.
  echo app.py not found. Put this file in the same folder as app.py and run it again.
  pause
  exit /b 1
)

if not exist venv (
  echo Creating virtual environment, please wait...
  %PY% -m venv venv
)
call venv\Scripts\activate

echo Checking/installing requirements...
pip install -r requirements.txt

echo.
echo Starting ARIADNE at http://127.0.0.1:8123
echo (Optional Streamlit UI: run "streamlit run streamlit_app.py")
echo To stop the app, close this window.
start "" cmd /c "timeout /t 4 >nul & start http://127.0.0.1:8123"
python app.py
pause
