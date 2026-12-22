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

using System.Text.Json;
using System.Text.Json.Serialization;

namespace AnniAudio.Client;

// The parts of GET /api/state (and the live stream) a client needs. Unknown
// fields are ignored, missing ones keep their defaults.

public sealed record MixerGroup
{
    public uint Id { get; init; }
    public string Name { get; init; } = "";
    public string Color { get; init; } = "#3b82f6";
    public IReadOnlyList<uint> InputIds { get; init; } = [];
    public IReadOnlyList<string> OutputIds { get; init; } = [];
    public IReadOnlyDictionary<string, double> OutputGains { get; init; } = new Dictionary<string, double>();
    public double Volume { get; init; } = 100; // percent, 0-200
    public bool Muted { get; init; }
    public double Peak { get; init; }
    public double Rms { get; init; }
}

public sealed record MixerOutput
{
    public const string AutomaticName = "Automatic output";

    public string Name { get; init; } = "";
    public string Device { get; init; } = ""; // the device it plays on (the automatic output's)
    public double Master { get; init; } = 100; // percent; Windows' volume while WindowsVolumeActive
    public bool Muted { get; init; }
    public bool WindowsVolumeActive { get; init; }
    public IReadOnlyList<uint> GroupIds { get; init; } = [];
    public double MasterPeak { get; init; }
    public double MasterRms { get; init; }
    public string Status { get; init; } = "idle"; // active | idle | offline | error
    public string Error { get; init; } = "";

    [JsonIgnore] public bool IsAutomatic => Name == AutomaticName;
    // A master that is the Windows volume ends at Windows' 100 %.
    [JsonIgnore] public double MaxMaster => WindowsVolumeActive ? 100 : 200;
}

public sealed record MixerInput
{
    public uint Id { get; init; }
    public string Name { get; init; } = "";
    public string Type { get; init; } = "device";
    public string Source { get; init; } = "";
    public double Volume { get; init; } = 100;
    public bool Muted { get; init; }
    public double Peak { get; init; }
    public double Rms { get; init; }
    public string Status { get; init; } = "idle";
    public bool Spatial { get; init; }
    public double Azimuth { get; init; } // degrees, 0 = front, +90 = left
    public double Elevation { get; init; }
}

public sealed record MixerState
{
    public bool Running { get; init; }
    public IReadOnlyList<MixerInput> Inputs { get; init; } = [];
    public IReadOnlyList<MixerGroup> Groups { get; init; } = [];
    public IReadOnlyList<MixerOutput> Outputs { get; init; } = [];

    public static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);

    public static MixerState Parse(string json) =>
        JsonSerializer.Deserialize<MixerState>(json, Json) ?? new MixerState();
}

public sealed record MixerHealth
{
    public bool Ok { get; init; }
    public string Version { get; init; } = "";
    public uint Pid { get; init; }
    // What the engine worked around or cannot do right now, as sentences (a
    // config it had to repair, one-cable mode unable to keep the default).
    public string[] Problems { get; init; } = [];
}

// Linear 0..1 (or above) peak to a 0..1 meter position on a dB scale: -60 dB
// is empty, 0 dB full. The same scale as the TUI's meters.
public static class Meter
{
    public const double FloorDb = -60;

    public static double Position(double linear)
    {
        if (linear <= 0) return 0;
        var db = 20 * Math.Log10(linear);
        return Math.Clamp((db - FloorDb) / -FloorDb, 0, 1);
    }
}
