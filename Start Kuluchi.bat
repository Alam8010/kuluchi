@echo off
title Starting Kuluchi
cd /d "%~dp0"
set "HOME_OF_KULUCHI=%USERPROFILE%\.kuluchi"
if defined KULUCHI_HOME set "HOME_OF_KULUCHI=%KULUCHI_HOME%"
set "PROGRAMS=%HOME_OF_KULUCHI%\venv\Scripts"

if not exist "%PROGRAMS%\pythonw.exe" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" || goto problem
)
if not exist "%HOME_OF_KULUCHI%\ready" (
    echo Checking that everything is there...
    "%PROGRAMS%\python.exe" -m kuluchi --check || goto problem
    "%PROGRAMS%\python.exe" -m kuluchi.shortcut
)
start "" "%PROGRAMS%\pythonw.exe" -m kuluchi
exit /b

:problem
echo.
pause
exit /b 1
