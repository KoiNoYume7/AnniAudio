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

public sealed partial class GroupViewModel(uint id, MixerApi? api, LatestWins writes) : ChannelViewModel
{
    public uint Id { get; } = id;

    public void Apply(MixerGroup g, MixerState state)
    {
        Name = g.Name;
        Glyph = GlyphFor(g.Name);
        SetColor(ParseColor(g.Color, Color.FromArgb(0xff, 0x3b, 0x82, 0xf6)));
        var sources = g.InputIds
            .Select(i => state.Inputs.FirstOrDefault(x => x.Id == i)?.Name)
            .OfType<string>()
            .ToList();
        Subtitle = sources.Count switch
        {
            0 => Text.Get("NoSources"),
            1 => sources[0],
            _ => Text.Format("SourcesMany", sources[0], sources.Count - 1),
        };
        ApplyLevels(g.Volume, g.Muted, g.Peak);
    }

    protected override void SendVolume(double volume)
    {
        if (api is { } a) writes.Submit($"group/{Id}/volume", () => a.SetGroupAsync(Id, volume: volume));
    }

    protected override void SendMuted(bool muted)
    {
        if (api is { } a) writes.Submit($"group/{Id}/muted", () => a.SetGroupAsync(Id, muted: muted));
    }

    // A fitting icon for the usual group names; a speaker otherwise.
    private static string GlyphFor(string name)
    {
        var n = name.ToLowerInvariant();
        if (n.Contains("music") || n.Contains("spotify")) return "";
        if (n.Contains("game")) return "";
        if (n.Contains("chat") || n.Contains("voice") || n.Contains("call") || n.Contains("discord")) return "";
        if (n.Contains("mic")) return "";
        if (n.Contains("media") || n.Contains("video") || n.Contains("movie")) return "";
        if (n.Contains("browser") || n.Contains("web")) return "";
        if (n.Contains("system") || n.Contains("windows")) return "";
        return "";
    }
}
