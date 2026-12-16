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
using Windows.UI;

namespace AnniAudio.Gui.ViewModels;

public sealed partial class OutputViewModel(string name, MixerApi? api, LatestWins writes, Color accent) : ChannelViewModel
{
    private string _status = "idle";

    public string Key { get; } = name;

    // active | idle | offline | error
    public string Status { get => _status; private set => SetProperty(ref _status, value); }

    public void Apply(MixerOutput o)
    {
        Name = o.IsAutomatic ? Text.Get("AutomaticOutput") : o.Name;
        var device = o.Device.Length > 0 ? o.Device : o.Name;
        Glyph = GlyphFor(device);
        SetColor(accent);
        MaxVolume = o.MaxMaster;
        Status = o.Status;
        RowOpacity = o.Status == "offline" ? 0.6 : 1.0;
        var status = o.Status switch
        {
            "active" => Text.Get("StatusActive"),
            "offline" => Text.Get("StatusOffline"),
            "error" => o.Error.Length > 0 ? o.Error : Text.Get("StatusError"),
            _ => Text.Get("StatusIdle"),
        };
        Subtitle = o.IsAutomatic && o.Device.Length > 0 ? $"{o.Device} · {status}" : status;
        ApplyLevels(o.Master, o.Muted, o.MasterPeak);
    }

    protected override void SendVolume(double volume)
    {
        if (api is { } a) writes.Submit($"output/{Key}/volume", () => a.SetOutputAsync(Key, volume: volume));
    }

    protected override void SendMuted(bool muted)
    {
        if (api is { } a) writes.Submit($"output/{Key}/muted", () => a.SetOutputAsync(Key, muted: muted));
    }

    private static string GlyphFor(string device)
    {
        var n = device.ToLowerInvariant();
        if (n.Contains("headphone") || n.Contains("headset") || n.Contains("buds") || n.Contains("earphone"))
            return "";
        if (n.Contains("cable") || n.Contains("line ")) return "";
        if (n.Contains("display") || n.Contains("hdmi") || n.Contains("samsung") || n.Contains("monitor"))
            return "";
        return "";
    }
}
