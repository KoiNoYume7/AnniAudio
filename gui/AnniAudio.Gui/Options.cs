// AnniAudio - system-wide audio mixer for Windows 11
// Copyright (C) 2026 KoiNoYume7
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.
//
// SPDX-License-Identifier: GPL-3.0-or-later

using AnniAudio.Client;

namespace AnniAudio.Gui;

// Command line: AnniAudio.exe [--port N] [--api-key KEY]
//   [--state-file state.json]   show a fixed state instead of a mixer (design, tests)
//   [--screenshot out.png]      render the window once, save it (plus out.json, the
//                               rows shown) and exit
//   [--theme light|dark]
public sealed record Options
{
    public int Port { get; init; } = MixerApi.DefaultPort;
    public string? ApiKey { get; init; }
    public string? StateFile { get; init; }
    public string? Screenshot { get; init; }
    public string? Theme { get; init; }

    public static Options Parse(IReadOnlyList<string> args)
    {
        var o = new Options();
        for (var i = 0; i < args.Count; i++)
        {
            string Next() => i + 1 < args.Count ? args[++i] : throw new ArgumentException($"{args[i]} needs a value");
            o = args[i] switch
            {
                "--port" => o with { Port = int.Parse(Next(), System.Globalization.CultureInfo.InvariantCulture) },
                "--api-key" => o with { ApiKey = Next() },
                "--state-file" => o with { StateFile = Next() },
                "--screenshot" => o with { Screenshot = Next() },
                "--theme" => o with { Theme = Next() },
                _ => o,
            };
        }
        return o;
    }
}
