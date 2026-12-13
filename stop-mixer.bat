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
rem Stops the running mixer. Safe to force-kill: the mixer autosaves its
rem config on every change, so no state is lost. Handy before rebuilding
rem (a running engine locks the file the linker wants to write).

set "STOPPED="
:: anniaudio-engine.exe since 0.4.0; route_cli.exe is the name before that.
for %%E in (anniaudio-engine.exe route_cli.exe) do (
    taskkill /IM %%E /F >nul 2>&1 && set "STOPPED=1"
)
if defined STOPPED (
    echo Mixer stopped.
) else (
    echo Mixer was not running.
)
