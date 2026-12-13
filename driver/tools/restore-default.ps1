# AnniAudio - system-wide audio mixer for Windows 11
# Copyright (C) 2026 KoiNoYume7
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

<#
.SYNOPSIS
    Restore the default Windows playback (render) endpoint.
.DESCRIPTION
    Uses anniaudio-engine default to switch the default render endpoint back to a
    physical device such as headphones or speakers. This is the safe fallback
    command after routing an app through the AnniAudio virtual cable.

    If the hint matches more than one endpoint, the first match is used.

    Usage:
      .\driver\tools\restore-default.ps1 [DeviceHint]
      .\driver\tools\anniaudio.ps1 restore-default [DeviceHint]

    Examples:
      .\driver\tools\restore-default.ps1
      .\driver\tools\restore-default.ps1 "Headphones (Crusher ANC 2)"
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Hint = "Headphones"
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path "$PSScriptRoot\..\.."
$RouteCli = "$RepoRoot\build\bin\Release\anniaudio-engine.exe"

if (!(Test-Path $RouteCli)) {
    Write-Error "anniaudio-engine.exe not found at $RouteCli. Build the project in Release first."
    exit 1
}

Write-Host "[restore-default] Restoring default playback to endpoint matching: $Hint" -ForegroundColor Cyan
& $RouteCli default $Hint
$exit = $LASTEXITCODE
if ($exit -ne 0) {
    Write-Host "[restore-default] No endpoint matched '$Hint'. Run one of the following:" -ForegroundColor Yellow
    Write-Host "  anniaudio-engine list" -ForegroundColor Yellow
    Write-Host "  .\driver\tools\anniaudio.ps1 restore-default '<exact name>'" -ForegroundColor Yellow
    exit $exit
}
Write-Host "[restore-default] Done." -ForegroundColor Green
