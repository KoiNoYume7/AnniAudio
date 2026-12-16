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
rem Stops the running mixer. It first asks it to stop (its watchdog then stops
rem too and moves a cable that is the Windows default to a real device until
rem the mixer runs again); what still runs after 10 s is force-killed, which is
rem safe: the mixer autosaves its config on every change. Handy before
rem rebuilding (a running engine locks the file the linker wants to write).

call :running || (
    echo Mixer was not running.
    exit /b 0
)
curl.exe -s -m 3 -X POST http://127.0.0.1:8850/api/shutdown >nul 2>&1
for /L %%i in (1,1,10) do (
    call :running || (
        echo Mixer stopped.
        exit /b 0
    )
    ping -n 2 127.0.0.1 >nul
)
:: anniaudio-engine.exe since 0.4.0; route_cli.exe is the name before that.
for %%E in (anniaudio-engine.exe route_cli.exe) do taskkill /IM %%E /F >nul 2>&1
echo Mixer stopped (it did not stop by itself within 10 s, so it was ended).
exit /b 0

:running
tasklist /FI "IMAGENAME eq anniaudio-engine.exe" /NH 2>nul | findstr /I /C:"anniaudio-engine.exe" >nul && exit /b 0
tasklist /FI "IMAGENAME eq route_cli.exe" /NH 2>nul | findstr /I /C:"route_cli.exe" >nul && exit /b 0
exit /b 1
