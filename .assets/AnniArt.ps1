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

#Requires -Version 7.0

# ------- ASCII ART ------- #
function Show-AnniArt {
    [CmdletBinding()]
    param(
        [string]$Text = 'ANNI'
    )

    try { Clear-Host } catch {}

    $asciiLines = @(
        '                                                                                              ',
        '                                                                                              ',
        '                                                                                              ',
        ' :::   ::: :::    ::: ::::    ::::  :::::::::: :::    :::     :::     ::::    :::     :::     ',
        ' :+:   :+: :+:    :+: +:+:+: :+:+:+ :+:        :+:    :+:   :+: :+:   :+:+:   :+:   :+: :+:   ',
        '  +:+ +:+  +:+    +:+ +:+ +:+:+ +:+ +:+        +:+    +:+  +:+   +:+  :+:+:+  +:+  +:+   +:+  ',
        '   +#++:   +#+    +:+ +#+  +:+  +#+ +#++:++#   +#++:++#++ +#++:++#++: +#+ +:+ +#+ +#++:++#++: ',
        '    +#+    +#+    +#+ +#+       +#+ +#+        +#+    +#+ +#+     +#+ +#+  +#+#+# +#+     +#+ ',
        '    #+#    #+#    #+# #+#       #+# #+#        #+#    #+# #+#     #+# #+#   #+#+# #+#     #+# ',
        '    ###     ########  ###       ### ########## ###    ### ###     ### ###    #### ###     ### ',
        '                                                                                              ',
        '                                                                                              ',
        '                                                                                              '
    )

    $startColor = @{ R = 0; G = 255; B = 255 }   # Cyan
    $endColor = @{ R = 255; G = 0; B = 0 }       # Red

    function Get-InterpolatedColor {
        param([int]$pos, [int]$max, $start, $end)
        $r = [math]::Round($start.R + ($end.R - $start.R) * ($pos / $max))
        $g = [math]::Round($start.G + ($end.G - $start.G) * ($pos / $max))
        $b = [math]::Round($start.B + ($end.B - $start.B) * ($pos / $max))
        return @{ R = $r; G = $g; B = $b }
    }

    function Write-ColorChar {
        param([char]$char, [int]$r, [int]$g, [int]$b)
        $esc = "`e[38;2;${r};${g};${b}m"
        $reset = "`e[0m"
        Write-Host -NoNewline "${esc}${char}${reset}"
    }

    foreach ($line in $asciiLines) {
        $chars = $line.ToCharArray()
        $maxIndex = $chars.Length - 1
        for ($i = 0; $i -le $maxIndex; $i++) {
            $color = Get-InterpolatedColor -pos $i -max $maxIndex -start $startColor -end $endColor
            Write-ColorChar -char $chars[$i] -r $color.R -g $color.G -b $color.B
        }
        Write-Host ''
    }
}
# ------- END ASCII ART ------- #
