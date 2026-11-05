@echo off
setlocal

cd /d "%~dp0"

if not exist "build\bin\Release\route_cli.exe" (
    if not exist "build\bin\Debug\route_cli.exe" (
        echo WARNING: route_cli.exe not found. Build it first with:
        echo   cmake --build build --target route_cli --config Release
        echo.
    )
)

echo.
echo ===========================================================
echo  AnniAudio Mixer TUI
echo ===========================================================
echo.
echo  Usage: mixer-tui.bat [PORT]
echo  Default port is 8850.
echo.
echo  Make sure the mixer is running. If not, run start-mixer.bat first.
echo.

set PORT=%~1
if "%PORT%"=="" set PORT=8850

chcp 65001 >nul

:: Prefer the py launcher so we run the newest installed Python (the TUI deps
:: need >=3.10); fall back to whatever `python` is on PATH.
where py >nul 2>&1
if %errorlevel% == 0 (
    set "PYCMD=py -3"
) else (
    set "PYCMD=python"
)

%PYCMD% -c "import curses" 2>nul
if errorlevel 1 (
    echo Installing windows-curses package...
    %PYCMD% -m pip install windows-curses
    if errorlevel 1 (
        echo Failed to install windows-curses. Please run:
        echo   %PYCMD% -m pip install windows-curses
        pause
        exit /b 1
    )
)

%PYCMD% -c "import winappaudiorouter" 2>nul
if errorlevel 1 (
    echo Installing winappaudiorouter for per-app VAC routing...
    %PYCMD% -m pip install winappaudiorouter
    if errorlevel 1 (
        echo Failed to install winappaudiorouter. Please run:
        echo   %PYCMD% -m pip install winappaudiorouter
        pause
        exit /b 1
    )
)

%PYCMD% scripts\mixer_tui.py --port %PORT%
