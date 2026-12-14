@echo off
setlocal
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 scripts\pt.py %*
) else (
    python -X utf8 scripts\pt.py %*
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" (
    echo Check Python 3.11+ and run python -m pip install -r requirements.txt in this folder.
    if "%~1"=="" pause
)
exit /b %result%
