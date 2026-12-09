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

@{
    RootModule        = 'AnniLog.psm1'
    ModuleVersion     = '1.0.0'
    GUID              = '51043702-67e4-4abe-8567-49efe5f52f51'
    Author            = 'KoiNoYume7'
    Description       = 'Reusable structured logging module with levelled console and file output.'
    PowerShellVersion = '7.0'
    FunctionsToExport = @(
        'Initialize-AnniLog',
        'Write-AnniLog',
        'Close-AnniLog'
    )
    CmdletsToExport   = @()
    VariablesToExport  = @()
    AliasesToExport    = @()
}
