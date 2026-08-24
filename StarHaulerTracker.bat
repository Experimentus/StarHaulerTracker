@echo off
setlocal EnableExtensions
title StarHaulerTracker

cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo Python was not found on PATH.
    echo Install Python 3.10+ from https://www.python.org/downloads/
    echo and make sure "Add python.exe to PATH" is checked during install.
    echo.
    pause
    exit /b 1
)

if not exist "venv\Scripts\python.exe" (
    echo.
    echo Setting up StarHaulerTracker for the first time, please wait...
    python -m venv venv
    if errorlevel 1 (
        echo Failed to create the virtual environment.
        pause
        exit /b 1
    )
)

venv\Scripts\python.exe -m pip install --quiet --upgrade pip
venv\Scripts\python.exe -m pip install --quiet -r requirements.txt
if errorlevel 1 (
    echo.
    echo Failed to install dependencies. Check your internet connection and try again.
    pause
    exit /b 1
)

venv\Scripts\python.exe starhaulertracker\check_setup.py
if errorlevel 1 (
    echo Press any key to continue anyway...
    pause >nul
) else (
    timeout /t 5
)

rem Runs detached with pythonw.exe (no console window). Look for the
rem StarHaulerTracker icon in the system tray -- right-click it to open the
rem dashboard or exit. If the tray icon never appears, check
rem starhaulertracker\data\app.log for what went wrong.
start "" "venv\Scripts\pythonw.exe" starhaulertracker\app.py
