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

using CommunityToolkit.Mvvm.ComponentModel;
using Microsoft.UI;
using Microsoft.UI.Xaml.Media;
using Windows.UI;

namespace AnniAudio.Gui.ViewModels;

// One row of the mixer: a group or an output. Values from the mixer arrive
// through Apply...(); values the user changes go out through Send...() and are
// held for HoldTime against older values still on their way from the mixer.
public abstract partial class ChannelViewModel : ObservableObject
{
    public static readonly TimeSpan HoldTime = TimeSpan.FromSeconds(1.5);

    private string _name = "";
    private string _subtitle = "";
    private double _volume;
    private double _maxVolume = 200;
    private bool _muted;
    private double _meter;
    private string _glyph = "";
    private Brush _accent = new SolidColorBrush(Colors.SteelBlue);
    private Brush _accentSoft = new SolidColorBrush(Colors.Transparent);
    private bool _applying;
    private DateTime _volumeHeld;
    private DateTime _mutedHeld;

    public string Name { get => _name; protected set => SetProperty(ref _name, value); }
    public string Subtitle { get => _subtitle; protected set => SetProperty(ref _subtitle, value); }
    public string Glyph { get => _glyph; protected set => SetProperty(ref _glyph, value); }
    public Brush Accent { get => _accent; private set => SetProperty(ref _accent, value); }
    public Brush AccentSoft { get => _accentSoft; private set => SetProperty(ref _accentSoft, value); }
    public double MaxVolume { get => _maxVolume; protected set => SetProperty(ref _maxVolume, value); }

    public double Volume
    {
        get => _volume;
        set
        {
            value = Math.Clamp(Math.Round(value), 0, MaxVolume);
            if (!SetProperty(ref _volume, value)) return;
            OnPropertyChanged(nameof(VolumeText));
            if (_applying) return;
            _volumeHeld = DateTime.UtcNow + HoldTime;
            SendVolume(value);
        }
    }

    public bool Muted
    {
        get => _muted;
        set
        {
            if (!SetProperty(ref _muted, value)) return;
            OnPropertyChanged(nameof(MuteGlyph));
            OnPropertyChanged(nameof(LevelOpacity));
            OnPropertyChanged(nameof(MuteTip));
            if (_applying) return;
            _mutedHeld = DateTime.UtcNow + HoldTime;
            SendMuted(value);
        }
    }

    // 0..1 on the meter's dB scale.
    public double Meter { get => _meter; private set => SetProperty(ref _meter, value); }

    public string VolumeText => $"{Volume:0}%";
    public string MuteGlyph => Muted ? "" : "";
    public string MuteTip => Text.Get(Muted ? "Unmute" : "Mute");
    public double LevelOpacity => Muted ? 0.45 : 1.0;

    // Rows of devices that aren't there are dimmed.
    private double _rowOpacity = 1.0;
    public double RowOpacity { get => _rowOpacity; protected set => SetProperty(ref _rowOpacity, value); }

    protected abstract void SendVolume(double volume);
    protected abstract void SendMuted(bool muted);

    // A level from the mixer; ignored while a value the user set is held.
    protected void ApplyLevels(double volume, bool muted, double peak)
    {
        var now = DateTime.UtcNow;
        _applying = true;
        try
        {
            if (now >= _volumeHeld) Volume = volume;
            if (now >= _mutedHeld) Muted = muted;
        }
        finally
        {
            _applying = false;
        }
        // Fast attack, slow release: the stream comes 5 times a second.
        var target = Client.Meter.Position(peak);
        Meter = target >= Meter ? target : Math.Max(target, Meter - 0.12);
    }

    protected void SetColor(Color color)
    {
        if (Accent is SolidColorBrush a && a.Color == color) return;
        Accent = new SolidColorBrush(color);
        AccentSoft = new SolidColorBrush(Color.FromArgb(0x2e, color.R, color.G, color.B));
    }

    public static Color ParseColor(string hex, Color fallback)
    {
        hex = hex.TrimStart('#');
        if (hex.Length != 6 || !uint.TryParse(hex, System.Globalization.NumberStyles.HexNumber, null, out var v))
            return fallback;
        return Color.FromArgb(0xff, (byte)(v >> 16), (byte)(v >> 8), (byte)v);
    }
}
