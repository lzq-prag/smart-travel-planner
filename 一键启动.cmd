@echo off
setlocal
set PYTHONIOENCODING=utf-8
cd /d "%~dp0" || goto error
title Travel Planner
if not exist ".venv\Scripts\python.exe" (
    echo Python environment missing: .venv\Scripts\python.exe
    goto error
)
".venv\Scripts\python.exe" -u "backend\scripts\start_local.py" %*
if not errorlevel 1 exit /b 0
:error
pause
exit /b 1
