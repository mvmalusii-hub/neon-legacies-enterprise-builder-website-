@echo off
REM Keep the CEO alive on Windows without a service manager.
REM If python exits for any reason (crash, Ollama restart, sleep/resume) this
REM loop restarts it 10 seconds later. Register it with install-windows.ps1.
setlocal
cd /d "%~dp0..\.."
:loop
python -m ceo.cli run
echo [%date% %time%] ceo exited with %errorlevel%, restarting in 10s >> ceo\var\ceo.log
timeout /t 10 /nobreak >nul
goto loop
