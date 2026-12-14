@echo off
setlocal
call "%~dp0PT.cmd" --final %*
set "result=%errorlevel%"
if not "%result%"=="0" if "%~1"=="" pause
exit /b %result%
