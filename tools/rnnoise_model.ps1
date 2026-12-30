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

# Download RNNoise's trained model into the submodule and unpack it (CI and a
# fresh checkout). The name of the file is its checksum; a file that is already
# there is checked and used.

$ErrorActionPreference = 'Stop'
Push-Location "$PSScriptRoot/../engine/third_party/rnnoise"
try {
    $hash = (Get-Content model_version -Raw).Trim()
    $file = "rnnoise_data-$hash.tar.gz"
    if (-not (Test-Path $file)) {
        Invoke-WebRequest "https://media.xiph.org/rnnoise/models/$file" -OutFile $file
    }
    $actual = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $hash) {
        Remove-Item $file
        throw "RNNoise model checksum mismatch: $actual"
    }
    tar -xzf $file
    if ($LASTEXITCODE) { throw "tar failed: $LASTEXITCODE" }
} finally {
    Pop-Location
}
