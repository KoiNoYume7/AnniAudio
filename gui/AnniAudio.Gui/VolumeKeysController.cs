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

using System.Threading.Channels;
using AnniAudio.Client;
using AnniAudio.Gui.Shell;

namespace AnniAudio.Gui;

// Volume keys on a group (0.13.1). The hook asks Takes() synchronously, from
// what is known; the work (fresh state, the change, the overlay) happens on
// a worker. Rules in AnniAudio.Client.VolumeKeyLogic.
public sealed class VolumeKeysController : IAsyncDisposable
{
    private static readonly TimeSpan Fresh = TimeSpan.FromSeconds(1);
    private static readonly TimeSpan Poll = TimeSpan.FromSeconds(3);

    private readonly MixerApi _api;
    private readonly LatestWins _writes = new();
    private readonly Channel<(KeyPress Press, string? Exe)> _presses = Channel.CreateUnbounded<(KeyPress, string?)>();
    private readonly CancellationTokenSource _stop = new();
    private readonly Dictionary<uint, (double Volume, bool Muted, DateTime Until)> _held = [];
    private readonly Task _worker;
    private readonly Task _poller;
    private volatile MixerState? _state; // null: no mixer
    private DateTime _stateAt;
    private VolumeKeySettings _settings;

    public VolumeKeysController(MixerApi api, VolumeKeySettings settings)
    {
        _api = api;
        _settings = settings;
        _worker = Task.Run(WorkAsync);
        _poller = Task.Run(PollAsync);
    }

    // After each handled key, with what to show (on a worker thread).
    public event Action<KeyFeedback>? Feedback;

    // Settings changed by the keys themselves (Ctrl + volume key).
    public event Action<VolumeKeySettings>? SettingsChanged;

    public VolumeKeySettings Settings
    {
        get => _settings;
        set => _settings = value;
    }

    public MixerState? KnownState => _state;

    // The hook's question; must answer at once.
    public bool OnKey(KeyPress press)
    {
        var exe = _settings.FollowFocusedApp ? ForegroundApp.ExeName() : null;
        if (!VolumeKeyLogic.Takes(press, _settings, _state, exe)) return false;
        _presses.Writer.TryWrite((press, exe));
        return true;
    }

    // Handles a press now (simulated keys, tests); returns what it did.
    public async Task<KeyAction> PressAsync(KeyPress press, string? exe)
    {
        var state = await FreshStateAsync();
        if (state is null) return new KeyAction.PassThrough();
        var action = VolumeKeyLogic.Decide(press, _settings, WithHeld(state), exe);
        await ApplyAsync(action, state, wait: true);
        return action;
    }

    public async ValueTask DisposeAsync()
    {
        _presses.Writer.TryComplete();
        _stop.Cancel();
        try
        {
            await Task.WhenAll(_worker, _poller);
        }
        catch (OperationCanceledException)
        {
        }
        _stop.Dispose();
    }

    private async Task WorkAsync()
    {
        await foreach (var (press, exe) in _presses.Reader.ReadAllAsync())
        {
            try
            {
                var state = await FreshStateAsync();
                if (state is null) continue;
                var action = VolumeKeyLogic.Decide(press, _settings, WithHeld(state), exe);
                await ApplyAsync(action, state, wait: false);
            }
            catch (MixerException)
            {
                _state = null; // the next key goes to Windows
            }
        }
    }

    // Keeps the known state current enough for Takes(); cheap (one local GET).
    private async Task PollAsync()
    {
        while (!_stop.IsCancellationRequested)
        {
            await FreshStateAsync(force: true);
            try
            {
                await Task.Delay(Poll, _stop.Token);
            }
            catch (OperationCanceledException)
            {
                return;
            }
        }
    }

    private async Task<MixerState?> FreshStateAsync(bool force = false)
    {
        if (!force && _state is { } s && DateTime.UtcNow - _stateAt < Fresh) return s;
        try
        {
            var state = await _api.StateAsync(_stop.Token);
            _state = state;
            _stateAt = DateTime.UtcNow;
        }
        catch (Exception e) when (e is MixerException or OperationCanceledException)
        {
            _state = null;
        }
        return _state;
    }

    // Values just set by the keys win over a state that may not show them yet,
    // so fast presses add up.
    private MixerState WithHeld(MixerState state)
    {
        var now = DateTime.UtcNow;
        lock (_held)
        {
            if (_held.Count == 0) return state;
            return state with
            {
                Groups = state.Groups.Select(g =>
                    _held.TryGetValue(g.Id, out var h) && h.Until > now ? g with { Volume = h.Volume, Muted = h.Muted } : g).ToList(),
            };
        }
    }

    private async Task ApplyAsync(KeyAction action, MixerState state, bool wait)
    {
        switch (action)
        {
            case KeyAction.SetGroup s:
                lock (_held) _held[s.GroupId] = (s.Volume, s.Muted, DateTime.UtcNow + ChannelHold);
                if (wait)
                    await _api.SetGroupAsync(s.GroupId, s.Volume, s.Muted);
                else
                    _writes.Submit($"group/{s.GroupId}", () => _api.SetGroupAsync(s.GroupId, s.Volume, s.Muted));
                break;
            case KeyAction.SelectTarget t:
                _settings = _settings with { Target = t.Target };
                SettingsChanged?.Invoke(_settings);
                break;
            default:
                return;
        }
        Feedback?.Invoke(VolumeKeyLogic.Feedback(action, WithHeld(state)));
    }

    private static readonly TimeSpan ChannelHold = TimeSpan.FromSeconds(1.5);
}
