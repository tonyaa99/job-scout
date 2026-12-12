@echo off
rem Job Scout - starts the local job search site and opens it in the browser.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating Python environment...
  py -3.12 -m venv .venv || python -m venv .venv
)
if not exist ".venv\installed.flag" (
  echo Installing dependencies...
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt && echo ok> ".venv\installed.flag"
)

rem Already running? Just open the site instead of starting a second server.
netstat -ano | findstr /r /c:"127.0.0.1:8000 .*LISTENING" >nul
if not errorlevel 1 (
  start http://localhost:8000
  exit /b
)

rem Open the browser a couple of seconds after the server starts.
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:8000"

echo Job Scout is running at http://localhost:8000  (close this window to stop)
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
