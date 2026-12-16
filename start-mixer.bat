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

cd /d "%~dp0"

set "ENGINE=build\bin\Release\anniaudio-engine.exe"
if not exist "%ENGINE%" (
    echo ERROR: anniaudio-engine.exe not found. Build it first with:
    echo   cmake --build build --target anniaudio-engine --config Release
    pause
    exit /b 1
)

:: Without an argument the engine uses %APPDATA%\AnniAudio\mixers\main.json,
:: creating it (or migrating the pre-0.4.0 config\mixers\main.json) on first run.
if "%~1"=="" (
    echo Starting the mixer on port 8850...
    start "AnniAudio Mixer" "%ENGINE%" watch --port 8850
) else (
    echo Starting the mixer with %~1 on port 8850...
    start "AnniAudio Mixer" "%ENGINE%" watch "%~1" --port 8850
)
