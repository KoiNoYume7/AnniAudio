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

if not exist "build\bin\Release\route_cli.exe" (
    echo ERROR: route_cli.exe not found. Build it first with:
    echo   cmake --build build --target route_cli --config Release
    pause
    exit /b 1
)

set CONFIG=%~1
if "%CONFIG%"=="" (
    if not exist "config\mixers\main.json" (
        if exist "config\mixers\default.json" (
            copy /Y "config\mixers\default.json" "config\mixers\main.json" >nul
        ) else (
            echo ERROR: No mixer config found. Create config\mixers\main.json or default.json.
            pause
            exit /b 1
        )
    )
    set CONFIG=config\mixers\main.json
)

echo Starting mixer with %CONFIG% on port 8850...
start "AnniAudio Mixer" "build\bin\Release\route_cli.exe" mixer "%CONFIG%" --port 8850
