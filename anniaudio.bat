@echo off
:: AnniAudio - system-wide audio mixer for Windows 11
:: Copyright (C) 2026 KoiNoYume7
::
:: This program is free software: you can redistribute it and/or modify
:: it under the terms of the GNU General Public License as published by
:: the Free Software Foundation, either version 3 of the License, or
:: (at your option) any later version.
::
:: This program is distributed in the hope that it will be useful,
:: but WITHOUT ANY WARRANTY; without even the implied warranty of
:: MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
:: GNU General Public License for more details.
::
:: You should have received a copy of the GNU General Public License
:: along with this program.  If not, see <https://www.gnu.org/licenses/>.
::
:: SPDX-License-Identifier: GPL-3.0-or-later

setlocal

:: AnniAudio Textual TUI (mixer + dev tools in one app).
::   anniaudio.bat                 mixer UI on port 8850
::   anniaudio.bat dev             same app, opened on the Logs view
::   anniaudio.bat check [suites]  run lint/build/unit/dsp/api/tui checks headless
::   anniaudio.bat --port 8851     any other option is passed through
::
:: Runs from a virtual environment in .venv. The first start creates it
:: (reusing packages already installed for the system Python) and installs
:: the shared Anni package from ..\Anni (or ANNI_ROOT) plus AnniAudio itself,
:: editable.

cd /d "%~dp0"
chcp 65001 >nul

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "ANNI_DIR=%~dp0..\Anni"
if defined ANNI_ROOT set "ANNI_DIR=%ANNI_ROOT%"

if not exist "%VENV_PY%" (
    if not exist "%ANNI_DIR%\pyproject.toml" (
        echo The shared Anni package was not found: %ANNI_DIR%
        echo Clone it next to this folder, or set ANNI_ROOT to it, then run this again.
        pause
        exit /b 1
    )
    where py >nul 2>&1
    if errorlevel 1 (
        python -m venv --system-site-packages "%~dp0.venv"
    ) else (
        py -3 -m venv --system-site-packages "%~dp0.venv"
    )
    if not exist "%VENV_PY%" (
        echo Could not create the virtual environment in .venv
        pause
        exit /b 1
    )
)

"%VENV_PY%" -c "import anni, anniaudio, textual, httpx" 2>nul
if errorlevel 1 (
    echo Installing AnniAudio and the shared Anni package into .venv ...
    "%VENV_PY%" -m pip install -e "%ANNI_DIR%" -e "%~dp0.[dev]"
    if errorlevel 1 (
        echo Failed. Run:  .venv\Scripts\python.exe -m pip install -e "%ANNI_DIR%" -e .[dev]
        pause
        exit /b 1
    )
)

"%VENV_PY%" -m anniaudio %*
