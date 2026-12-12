@echo off
rem Job Scout - stops the background server (the one listening on port 8000).
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r /c:"127.0.0.1:8000 .*LISTENING"') do taskkill /f /pid %%p >nul 2>&1
echo Job Scout stopped.
timeout /t 2 >nul
