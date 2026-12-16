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

:: The AnniAudio GUI (WinUI 3). Builds it on first use (needs the .NET 10
:: SDK), then opens it. Arguments pass through, e.g. --port 8851.

cd /d "%~dp0"
set "GUI=%~dp0gui\AnniAudio.Gui\bin\Release\net10.0-windows10.0.22621.0\win-x64\AnniAudio.exe"

if not exist "%GUI%" (
    where dotnet >nul 2>&1
    if errorlevel 1 (
        echo The GUI is not built and the .NET 10 SDK was not found.
        echo Install it from https://dotnet.microsoft.com/download, then run this again.
        pause
        exit /b 1
    )
    echo Building the GUI (first start only^)...
    dotnet build "%~dp0gui\AnniAudio.slnx" -c Release -nologo -v quiet
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

start "" "%GUI%" %*
