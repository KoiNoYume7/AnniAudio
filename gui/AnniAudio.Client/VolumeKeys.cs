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

namespace AnniAudio.Client;

public enum VolumeKey
{
    Up,
    Down,
    Mute,
}

// A volume key as pressed: Ctrl + volume key switches what the keys control.
public sealed record KeyPress(VolumeKey Key, bool Ctrl = false);

public sealed record VolumeKeySettings
{
    public bool Enabled { get; init; } = true;

    // The group the keys control, by name; WindowsTarget hands them to Windows;
    // null: the first group.
    public string? Target { get; init; }

    public double Step { get; init; } = 2; // percent per press
    public bool FollowFocusedApp { get; init; }

    public const string WindowsTarget = "windows";
}

// What a key press does. PassThrough: Windows handles it as usual.
public abstract record KeyAction
{
    public sealed record PassThrough : KeyAction;

    public sealed record SetGroup(uint GroupId, double Volume, bool Muted) : KeyAction;

    // Ctrl + volume key: the keys now control Target (a group name or WindowsTarget).
    public sealed record SelectTarget(string Target) : KeyAction;
}

// What the overlay shows after a key press.
public sealed record KeyFeedback(string Title, double Volume, bool Muted, string Color, bool IsWindows, bool Switched);

// The volume keys' rules, free of Windows and UI so they can be tested.
public static class VolumeKeyLogic
{
    // The targets Ctrl + volume key cycles through: the groups in mixer order,
    // then Windows (the keys work as without AnniAudio).
    public static IReadOnlyList<string> Targets(MixerState state) =>
        [.. state.Groups.Select(g => g.Name), VolumeKeySettings.WindowsTarget];

    // The group the keys act on now: the focused app's group when following
    // it, else the chosen one (the first group when none is chosen or the
    // chosen one is gone). Null: Windows.
    public static MixerGroup? CurrentGroup(MixerState state, VolumeKeySettings settings, string? focusedExe)
    {
        if (settings.FollowFocusedApp && GroupOfApp(state, focusedExe) is { } followed) return followed;
        if (settings.Target == VolumeKeySettings.WindowsTarget) return null;
        return state.Groups.FirstOrDefault(g => g.Name == settings.Target) ?? state.Groups.FirstOrDefault();
    }

    // The group an app plays through: the group fed by its application input.
    public static MixerGroup? GroupOfApp(MixerState state, string? exe)
    {
        if (string.IsNullOrEmpty(exe)) return null;
        var inputs = state.Inputs
            .Where(i => i.Type == "application" && string.Equals(i.Source, exe, StringComparison.OrdinalIgnoreCase))
            .Select(i => i.Id)
            .ToHashSet();
        return inputs.Count == 0 ? null : state.Groups.FirstOrDefault(g => g.InputIds.Any(inputs.Contains));
    }

    // Whether AnniAudio takes the key (Windows doesn't see it). Decided at
    // once in the keyboard hook, from what is known: off, no mixer, or the
    // keys on Windows: Windows gets it.
    public static bool Takes(KeyPress press, VolumeKeySettings settings, MixerState? state, string? focusedExe)
    {
        if (!settings.Enabled || state is null || state.Groups.Count == 0) return false;
        if (press.Ctrl) return true; // switching targets, also away from Windows
        return CurrentGroup(state, settings, focusedExe) is not null;
    }

    public static KeyAction Decide(KeyPress press, VolumeKeySettings settings, MixerState state, string? focusedExe)
    {
        if (!Takes(press, settings, state, focusedExe)) return new KeyAction.PassThrough();
        if (press.Ctrl)
        {
            var targets = Targets(state);
            var current = CurrentGroup(state, settings with { FollowFocusedApp = false }, null)?.Name
                ?? VolumeKeySettings.WindowsTarget;
            var at = targets.ToList().IndexOf(current);
            var step = press.Key == VolumeKey.Down ? -1 : 1; // Ctrl + mute: next, like up
            var next = targets[((at + step) % targets.Count + targets.Count) % targets.Count];
            return new KeyAction.SelectTarget(next);
        }
        var g = CurrentGroup(state, settings, focusedExe)!;
        return press.Key switch
        {
            VolumeKey.Mute => new KeyAction.SetGroup(g.Id, g.Volume, !g.Muted),
            // Like Windows: keys stop at 100 % (a group already above stays reachable)
            // and turning it up unmutes.
            VolumeKey.Up => new KeyAction.SetGroup(g.Id, Math.Min(Math.Max(100, g.Volume), StepUp(g.Volume, settings.Step)), false),
            _ => new KeyAction.SetGroup(g.Id, Math.Max(0, StepDown(g.Volume, settings.Step)), g.Muted),
        };
    }

    // Values move on the step grid: from 51 % with 2 % steps, up is 52 and down 50.
    private static double StepUp(double v, double step) => step <= 0 ? v : (Math.Floor(v / step + 1e-9) + 1) * step;

    private static double StepDown(double v, double step) => step <= 0 ? v : (Math.Ceiling(v / step - 1e-9) - 1) * step;

    public static KeyFeedback Feedback(KeyAction action, MixerState state)
    {
        switch (action)
        {
            case KeyAction.SetGroup s:
                var g = state.Groups.First(x => x.Id == s.GroupId);
                return new KeyFeedback(g.Name, s.Volume, s.Muted, g.Color, false, false);
            case KeyAction.SelectTarget t when t.Target == VolumeKeySettings.WindowsTarget:
                return new KeyFeedback("Windows", 0, false, "", true, true);
            case KeyAction.SelectTarget t:
                var sel = state.Groups.First(x => x.Name == t.Target);
                return new KeyFeedback(sel.Name, sel.Volume, sel.Muted, sel.Color, false, true);
            default:
                return new KeyFeedback("Windows", 0, false, "", true, false);
        }
    }
}
