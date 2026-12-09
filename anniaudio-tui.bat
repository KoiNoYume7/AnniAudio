@echo off
setlocal

:: AnniAudio Textual TUI (mixer + dev tools in one app).
::   anniaudio-tui.bat                 mixer UI on port 8850
::   anniaudio-tui.bat dev             same app, opened on the Logs tab
::   anniaudio-tui.bat check [suites]  run lint/build/dsp/api/tui checks headless
::   anniaudio-tui.bat --port 8851     any other option is passed through

cd /d "%~dp0"
chcp 65001 >nul

where py >nul 2>&1
if %errorlevel% == 0 (
    set "PYCMD=py -3"
) else (
    set "PYCMD=python"
)

%PYCMD% -c "import textual, httpx" 2>nul
if errorlevel 1 (
    echo Installing TUI dependencies from tui\requirements.txt...
    %PYCMD% -m pip install -r tui\requirements.txt
    if errorlevel 1 (
        echo Failed. Run:  %PYCMD% -m pip install -r tui\requirements.txt
        pause
        exit /b 1
    )
)

set "PYTHONPATH=%~dp0tui;%PYTHONPATH%"
%PYCMD% -m anniaudio_tui %*
