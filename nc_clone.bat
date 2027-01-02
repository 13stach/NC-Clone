@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
if exist "%LOCALAPPDATA%\Programs\Thonny\python.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\Thonny;%PATH%"
)

where wt.exe >nul 2>nul
if %ERRORLEVEL%==0 (
    start "" wt.exe --title "NC Clone" -d "%APP_DIR%" cmd /k python.exe main.py
) else (
    cd /d "%APP_DIR%"
    python.exe main.py
)


