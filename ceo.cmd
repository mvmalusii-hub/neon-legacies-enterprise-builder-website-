@echo off
REM The front door on Windows: type `ceo doctor` instead of `python -m ceo.cli doctor`.
REM
REM   .\ceo.cmd doctor
REM   .\ceo.cmd status
REM   .\ceo.cmd add admin_manager "Fulfil order #1 - Construction roadmap" --payload industry=Construction
REM
REM To drop the .\ prefix, put this folder on PATH once (PowerShell):
REM   [Environment]::SetEnvironmentVariable("Path", $env:Path + ";$PWD", "User")
setlocal
pushd "%~dp0"

set "PYEXE=python"
where py >nul 2>nul && set "PYEXE=py -3"

%PYEXE% -m ceo.cli %*
set "CODE=%ERRORLEVEL%"

popd
exit /b %CODE%
