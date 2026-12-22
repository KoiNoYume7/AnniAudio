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

using System.Collections.ObjectModel;
using AnniAudio.Client;
using CommunityToolkit.Mvvm.ComponentModel;
using Microsoft.UI.Dispatching;
using Windows.UI;

namespace AnniAudio.Gui.ViewModels;

public enum Connection
{
    Connecting,
    Connected,
    Offline,
}

// The simple mode: groups, outputs and scenes of one mixer, kept live from
// its state stream. All members are used on the UI thread.
public sealed partial class MainViewModel : ObservableObject, IAsyncDisposable
{
    private readonly DispatcherQueue _ui;
    private readonly Options _options;
    private readonly MixerApi? _api;
    private StateStream? _stream;
    private readonly LatestWins _writes = new();
    private readonly Color _accent;
    private readonly DispatcherQueueTimer _scenesTimer;
    private Connection _connection = Connection.Connecting;
    private string _version = "";
    private string _message = "";
    private string _problems = "";
    private string _notice = "";
    private bool _hasState;
    private bool _pending;
    private MixerState? _latest;

    public MainViewModel(DispatcherQueue ui, Options options, Color accent)
    {
        _ui = ui;
        _options = options;
        _accent = accent;
        _writes.Failed += e => _ui.TryEnqueue(() => Message = e.Message);
        _scenesTimer = ui.CreateTimer();
        _scenesTimer.Interval = TimeSpan.FromSeconds(10);
        _scenesTimer.Tick += (_, _) => _ = RefreshScenesAsync();
        if (options.StateFile is null) _api = new MixerApi(options.Port, options.ApiKey);
    }

    public ObservableCollection<GroupViewModel> Groups { get; } = [];
    public ObservableCollection<OutputViewModel> Outputs { get; } = [];
    public ObservableCollection<string> Scenes { get; } = [];

    public event Action? FirstState;

    public Connection Connection
    {
        get => _connection;
        private set
        {
            if (!SetProperty(ref _connection, value)) return;
            OnPropertyChanged(nameof(ConnectionText));
            OnPropertyChanged(nameof(IsOffline));
        }
    }

    public bool IsOffline => Connection == Connection.Offline;

    public string ConnectionText => Connection switch
    {
        Connection.Connected => _version.Length > 0 ? Text.Format("ConnectedVersion", _version) : Text.Get("Connected"),
        Connection.Offline => Text.Get("Offline"),
        _ => Text.Get("Connecting"),
    };

    public string OfflineText => Text.Format("OfflineDetail", _options.Port);

    // A message for the user (a failed write); empty: none.
    public string Message
    {
        get => _message;
        set
        {
            if (SetProperty(ref _message, value)) OnPropertyChanged(nameof(HasMessage));
        }
    }

    public bool HasMessage => Message.Length > 0;

    // What the engine reports as wrong (/api/health problems), one per line;
    // empty: nothing. Read on connecting and every 10 s (0.13.9: until then
    // the GUI showed none of them).
    public string Problems
    {
        get => _problems;
        private set
        {
            if (SetProperty(ref _problems, value)) OnPropertyChanged(nameof(HasProblems));
        }
    }

    public bool HasProblems => Problems.Length > 0;

    // Good news for the user (diagnostics copied); empty: none.
    public string Notice
    {
        get => _notice;
        set
        {
            if (SetProperty(ref _notice, value)) OnPropertyChanged(nameof(HasNotice));
        }
    }

    public bool HasNotice => Notice.Length > 0;
    public bool HasGroups => Groups.Count > 0;
    public bool HasOutputs => Outputs.Count > 0;
    public bool HasScenes => Scenes.Count > 0;
    public bool NoGroups => _hasState && Groups.Count == 0;
    public bool HasState => _hasState;

    public async Task StartAsync()
    {
        if (_options.StateFile is { } file)
        {
            var text = await File.ReadAllTextAsync(file);
            var state = MixerState.Parse(text);
            var scenes = System.Text.Json.Nodes.JsonNode.Parse(text)?["scenes"]?.AsArray()
                .Select(s => s?.GetValue<string>()).OfType<string>() ?? [];
            SetScenes(scenes.ToList());
            _version = "demo";
            Connection = Connection.Connected;
            Apply(state);
            return;
        }
        _scenesTimer.Start();
        await ConnectAsync();
    }

    // Tray mode before the window first shows: scenes for the tray menu.
    public void StartBackground()
    {
        if (_api is null) return;
        _scenesTimer.Start();
        _ = RefreshScenesAsync();
    }

    // The live stream runs only while the window shows: hidden in the tray the
    // GUI costs nothing.
    public async Task SetVisibleAsync(bool visible)
    {
        if (_api is null) return;
        if (visible)
        {
            if (_stream is null) await ConnectAsync();
            return;
        }
        if (_stream is { } s)
        {
            _stream = null;
            await s.DisposeAsync();
        }
    }

    // Scenes for the tray menu: what is known now, refreshed every 10 s.
    public IReadOnlyList<string> KnownScenes => Scenes.ToList();

    private async Task ConnectAsync()
    {
        var stream = new StateStream(_options.Port, _options.ApiKey);
        _stream = stream;
        Connection = Connection.Connecting;
        stream.ConnectionChanged += up => _ui.TryEnqueue(() =>
        {
            if (_stream == stream) _ = OnConnectionAsync(up);
        });
        stream.StateReceived += OnStateReceived;
        stream.Start();
        _ = RefreshScenesAsync();
        // Not up after the first attempts: say so instead of "connecting" forever.
        await Task.Delay(TimeSpan.FromSeconds(2.5));
        if (_stream == stream && Connection == Connection.Connecting) Connection = Connection.Offline;
    }

    public async Task ApplySceneAsync(string name)
    {
        if (_api is null) return;
        try
        {
            await _api.ApplySceneAsync(name);
            Message = "";
        }
        catch (MixerException e)
        {
            Message = e.Message;
        }
    }

    public async ValueTask DisposeAsync()
    {
        _scenesTimer.Stop();
        if (_stream is not null) await _stream.DisposeAsync();
        _api?.Dispose();
    }

    private async Task OnConnectionAsync(bool up)
    {
        Connection = up ? Connection.Connected : Connection.Offline;
        if (!up) Problems = "";
        if (!up || _api is null) return;
        try
        {
            var health = await _api.HealthAsync();
            _version = health.Version;
            Problems = string.Join("\n", health.Problems);
            OnPropertyChanged(nameof(ConnectionText));
        }
        catch (MixerException)
        {
        }
        await RefreshScenesAsync();
    }

    // States come 5 times a second from a background thread; only the newest
    // one waiting is applied.
    private void OnStateReceived(MixerState state)
    {
        lock (_writes)
        {
            _latest = state;
            if (_pending) return;
            _pending = true;
        }
        _ui.TryEnqueue(() =>
        {
            MixerState s;
            lock (_writes)
            {
                s = _latest!;
                _pending = false;
            }
            Apply(s);
        });
    }

    private async Task RefreshScenesAsync()
    {
        if (_api is null) return;
        try
        {
            SetScenes(await _api.ScenesAsync());
            Problems = string.Join("\n", (await _api.HealthAsync()).Problems);
        }
        catch (MixerException)
        {
        }
    }

    private void SetScenes(IReadOnlyList<string> scenes)
    {
        if (scenes.SequenceEqual(Scenes)) return;
        Scenes.Clear();
        foreach (var s in scenes) Scenes.Add(s);
        OnPropertyChanged(nameof(HasScenes));
    }

    private void Apply(MixerState state)
    {
        Reconcile(Groups, state.Groups, (vm, g) => vm.Id == g.Id,
            g => new GroupViewModel(g.Id, _api, _writes), (vm, g) => vm.Apply(g, state));
        Reconcile(Outputs, state.Outputs, (vm, o) => vm.Key == o.Name,
            o => new OutputViewModel(o.Name, _api, _writes, _accent), (vm, o) => vm.Apply(o));
        var first = !_hasState;
        _hasState = true;
        OnPropertyChanged(nameof(HasGroups));
        OnPropertyChanged(nameof(HasOutputs));
        OnPropertyChanged(nameof(NoGroups));
        if (!first) return;
        OnPropertyChanged(nameof(HasState));
        FirstState?.Invoke();
    }

    // Brings rows to the mixer's order, keeping existing row objects (and so
    // the controls the user may be dragging).
    private static void Reconcile<TVm, TItem>(ObservableCollection<TVm> rows, IReadOnlyList<TItem> items,
        Func<TVm, TItem, bool> same, Func<TItem, TVm> create, Action<TVm, TItem> apply)
    {
        for (var i = rows.Count - 1; i >= 0; i--)
            if (!items.Any(it => same(rows[i], it))) rows.RemoveAt(i);
        for (var i = 0; i < items.Count; i++)
        {
            var item = items[i];
            var at = -1;
            for (var j = i; j < rows.Count; j++)
                if (same(rows[j], item)) { at = j; break; }
            TVm vm;
            if (at < 0)
            {
                vm = create(item);
                rows.Insert(i, vm);
            }
            else
            {
                vm = rows[at];
                if (at != i) rows.Move(at, i);
            }
            apply(vm, item);
        }
    }
}
