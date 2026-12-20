@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B "scripts\bootstrap.py"
) else (
    where py >nul 2>&1
    if errorlevel 1 (
        python -B "scripts\bootstrap.py"
    ) else (
        py -3 -B "scripts\bootstrap.py"
    )
)
if errorlevel 1 pause
