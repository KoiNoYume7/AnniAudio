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

// AnniAudio.Client.Tests [--port N --group ID --output NAME --scene NAME]
// The live tests need a sandbox mixer with that group, a muted output at 0 %
// and a saved scene (tests/gui/test_client.py sets one up). They only write
// group levels and keep the output muted at 0 %.

var failures = 0;
var argv = args.ToList();
string? Arg(string name)
{
    var i = argv.IndexOf(name);
    return i >= 0 && i + 1 < argv.Count ? argv[i + 1] : null;
}

async Task Test(string name, Func<Task> body)
{
    try
    {
        await body();
        Console.WriteLine($"PASS {name}");
    }
    catch (Exception e)
    {
        failures++;
        Console.WriteLine($"FAIL {name}: {e.GetType().Name}: {e.Message}");
    }
}

void Check(bool ok, string what)
{
    if (!ok) throw new InvalidOperationException(what);
}

async Task Eventually(Func<Task<bool>> ok, string what, double seconds = 3)
{
    var until = DateTime.UtcNow.AddSeconds(seconds);
    while (!await ok())
    {
        if (DateTime.UtcNow > until) throw new TimeoutException(what);
        await Task.Delay(50);
    }
}

// -- offline --------------------------------------------------------------

await Test("meter scale", () =>
{
    Check(Meter.Position(0) == 0, "silence is empty");
    Check(Meter.Position(1) == 1, "0 dB is full");
    Check(Math.Abs(Meter.Position(0.001) - 0) < 1e-9, "-60 dB is empty");
    Check(Math.Abs(Meter.Position(Math.Pow(10, -30 / 20.0)) - 0.5) < 1e-9, "-30 dB is half");
    Check(Meter.Position(4) == 1, "over 0 dB stays full");
    return Task.CompletedTask;
});

await Test("state parsing", () =>
{
    var s = MixerState.Parse("""
        {"running": true, "extra": [1, 2],
         "inputs": [{"id": 3, "name": "Spotify", "type": "application", "volume": 80.0, "muted": true,
                     "spatial": true, "azimuth": 30.0}],
         "groups": [{"id": 7, "name": "Music", "color": "#22c55e", "inputIds": [3],
                     "outputIds": ["Speakers"], "outputGains": {"Speakers": 90.0}, "volume": 50.0,
                     "muted": false, "peak": 0.25, "knobIndex": null}],
         "outputs": [{"name": "Automatic output", "device": "Headphones", "master": 40.0,
                      "windowsVolumeActive": true, "status": "active", "masterPeak": 0.5},
                     {"name": "Speakers", "master": 150.0, "status": "offline"}]}
        """);
    Check(s.Running, "running");
    Check(s.Inputs is [{ Id: 3, Volume: 80, Muted: true, Spatial: true, Azimuth: 30 }], "input");
    var g = s.Groups.Single();
    Check(g is { Id: 7, Name: "Music", Volume: 50, Muted: false, Peak: 0.25 }, "group levels");
    Check(g.InputIds.SequenceEqual([3u]) && g.OutputGains["Speakers"] == 90, "group routes");
    Check(s.Outputs[0] is { IsAutomatic: true, Device: "Headphones", MaxMaster: 100 }, "automatic output");
    Check(s.Outputs[1] is { IsAutomatic: false, MaxMaster: 200, Status: "offline" }, "plain output");
    return Task.CompletedTask;
});

await Test("latest wins: only the newest value goes out", async () =>
{
    var writes = new LatestWins();
    var sent = new List<int>();
    var gate = new TaskCompletionSource();
    var started = new TaskCompletionSource();
    writes.Submit("fader", async () =>
    {
        started.SetResult();
        await gate.Task; // the first send is slow: the rest arrive meanwhile
        lock (sent) sent.Add(1);
    });
    await started.Task;
    for (var i = 2; i <= 50; i++)
    {
        var v = i;
        writes.Submit("fader", () =>
        {
            lock (sent) sent.Add(v);
            return Task.CompletedTask;
        });
    }
    gate.SetResult();
    await Eventually(() => Task.FromResult(sent.Contains(50)), "the last value is sent");
    await Task.Delay(100);
    lock (sent) Check(sent.SequenceEqual([1, 50]), $"sent {string.Join(",", sent)}");
});

await Test("latest wins: keys are independent, failures are reported", async () =>
{
    var writes = new LatestWins();
    var failed = new List<string>();
    writes.Failed += e => { lock (failed) failed.Add(e.Message); };
    var done = 0;
    writes.Submit("a", () => throw new InvalidOperationException("boom"));
    writes.Submit("b", () => { Interlocked.Increment(ref done); return Task.CompletedTask; });
    await Eventually(() => Task.FromResult(done == 1 && failed.Count == 1), "both ran");
    Check(failed[0] == "boom", "the failure");
});

await Test("no mixer: a clear error", async () =>
{
    using var api = new MixerApi(1); // nothing listens on port 1
    try
    {
        await api.HealthAsync();
        throw new InvalidOperationException("no error");
    }
    catch (MixerException e)
    {
        Check(e.Status == 0 && e.Message.Contains("port 1"), e.Message);
    }
});

// -- volume keys -----------------------------------------------------------

MixerState KeysState() => MixerState.Parse("""
    {"inputs": [{"id": 1, "name": "Spotify", "type": "application", "source": "Spotify.exe"},
                {"id": 2, "name": "Mic", "type": "device", "source": "Microphone"}],
     "groups": [{"id": 10, "name": "Music", "color": "#22c55e", "inputIds": [1], "volume": 51},
                {"id": 11, "name": "Game", "inputIds": [], "volume": 100},
                {"id": 12, "name": "Chat", "inputIds": [2], "volume": 150, "muted": true}]}
    """);

await Test("keys: the chosen group, the first by default", () =>
{
    var s = KeysState();
    var up = new KeyPress(VolumeKey.Up);
    Check(VolumeKeyLogic.Decide(up, new VolumeKeySettings(), s, null) is KeyAction.SetGroup { GroupId: 10, Volume: 52 },
        "the first group, on the 2 % grid");
    Check(VolumeKeyLogic.Decide(up, new VolumeKeySettings { Target = "Game" }, s, null) is KeyAction.SetGroup { GroupId: 11, Volume: 100 },
        "keys stop at 100 %");
    Check(VolumeKeyLogic.Decide(new KeyPress(VolumeKey.Down), new VolumeKeySettings { Target = "Gone" }, s, null)
        is KeyAction.SetGroup { GroupId: 10, Volume: 50 }, "a missing group: the first");
    return Task.CompletedTask;
});

await Test("keys: mute, unmute by turning up, above 100 % stays reachable", () =>
{
    var s = KeysState();
    var chat = new VolumeKeySettings { Target = "Chat" };
    Check(VolumeKeyLogic.Decide(new KeyPress(VolumeKey.Mute), chat, s, null) is KeyAction.SetGroup { Muted: false, Volume: 150 }, "mute toggles");
    Check(VolumeKeyLogic.Decide(new KeyPress(VolumeKey.Up), chat, s, null) is KeyAction.SetGroup { Muted: false, Volume: 150 },
        "up unmutes and keeps 150 % (already above 100)");
    Check(VolumeKeyLogic.Decide(new KeyPress(VolumeKey.Down), chat, s, null) is KeyAction.SetGroup { Muted: true, Volume: 148 },
        "down keeps the mute");
    return Task.CompletedTask;
});

await Test("keys: Ctrl cycles groups, then Windows, and round", () =>
{
    var s = KeysState();
    KeyAction Next(string? target, VolumeKey key = VolumeKey.Up) =>
        VolumeKeyLogic.Decide(new KeyPress(key, Ctrl: true), new VolumeKeySettings { Target = target }, s, null);
    Check(Next(null) is KeyAction.SelectTarget { Target: "Game" }, "first -> second");
    Check(Next("Chat") is KeyAction.SelectTarget { Target: VolumeKeySettings.WindowsTarget }, "last group -> Windows");
    Check(Next(VolumeKeySettings.WindowsTarget) is KeyAction.SelectTarget { Target: "Music" }, "Windows -> first");
    Check(Next("Music", VolumeKey.Down) is KeyAction.SelectTarget { Target: VolumeKeySettings.WindowsTarget }, "back from the first");
    return Task.CompletedTask;
});

await Test("keys: Windows keeps them when off, on Windows, or without a mixer", () =>
{
    var s = KeysState();
    var up = new KeyPress(VolumeKey.Up);
    Check(!VolumeKeyLogic.Takes(up, new VolumeKeySettings { Enabled = false }, s, null), "off");
    Check(!VolumeKeyLogic.Takes(up, new VolumeKeySettings { Target = VolumeKeySettings.WindowsTarget }, s, null), "on Windows");
    Check(VolumeKeyLogic.Takes(new KeyPress(VolumeKey.Up, Ctrl: true), new VolumeKeySettings { Target = VolumeKeySettings.WindowsTarget }, s, null),
        "Ctrl still switches away from Windows");
    Check(!VolumeKeyLogic.Takes(up, new VolumeKeySettings(), null, null), "no mixer");
    Check(!VolumeKeyLogic.Takes(up, new VolumeKeySettings(), MixerState.Parse("{}"), null), "no groups");
    Check(VolumeKeyLogic.Decide(up, new VolumeKeySettings { Enabled = false }, s, null) is KeyAction.PassThrough, "pass through");
    return Task.CompletedTask;
});

await Test("keys: following the focused app", () =>
{
    var s = KeysState();
    var follow = new VolumeKeySettings { Target = "Game", FollowFocusedApp = true };
    var up = new KeyPress(VolumeKey.Up);
    Check(VolumeKeyLogic.Decide(up, follow, s, "spotify.exe") is KeyAction.SetGroup { GroupId: 10 }, "Spotify's group, any case");
    Check(VolumeKeyLogic.Decide(up, follow, s, "notepad.exe") is KeyAction.SetGroup { GroupId: 11 }, "an app in no group: the chosen one");
    Check(VolumeKeyLogic.Decide(up, follow with { Target = VolumeKeySettings.WindowsTarget }, s, "notepad.exe") is KeyAction.PassThrough,
        "an app in no group with the keys on Windows: Windows");
    Check(VolumeKeyLogic.Decide(new KeyPress(VolumeKey.Up, Ctrl: true), follow, s, "spotify.exe") is KeyAction.SelectTarget { Target: "Chat" },
        "Ctrl moves the chosen target, not the followed one");
    return Task.CompletedTask;
});

await Test("keys: what the overlay shows", () =>
{
    var s = KeysState();
    var f = VolumeKeyLogic.Feedback(new KeyAction.SetGroup(10, 60, false), s);
    Check(f is { Title: "Music", Volume: 60, Muted: false, Color: "#22c55e", IsWindows: false, Switched: false }, $"{f}");
    f = VolumeKeyLogic.Feedback(new KeyAction.SelectTarget(VolumeKeySettings.WindowsTarget), s);
    Check(f is { IsWindows: true, Switched: true }, $"{f}");
    f = VolumeKeyLogic.Feedback(new KeyAction.SelectTarget("Chat"), s);
    Check(f is { Title: "Chat", Volume: 150, Muted: true, Switched: true }, $"{f}");
    return Task.CompletedTask;
});

// -- live (sandbox) ------------------------------------------------------

if (Arg("--port") is { } portText)
{
    var port = int.Parse(portText, System.Globalization.CultureInfo.InvariantCulture);
    var groupId = uint.Parse(Arg("--group") ?? "0", System.Globalization.CultureInfo.InvariantCulture);
    var output = Arg("--output") ?? "";
    var scene = Arg("--scene") ?? "";
    using var api = new MixerApi(port);

    await Test("live: health", async () =>
    {
        var h = await api.HealthAsync();
        Check(h.Ok && h.Version.Length > 0 && h.Pid > 0, $"{h}");
    });

    await Test("live: group volume and mute", async () =>
    {
        await api.SetGroupAsync(groupId, volume: 33);
        await api.SetGroupAsync(groupId, muted: true);
        var g = (await api.StateAsync()).Groups.Single(x => x.Id == groupId);
        Check(g is { Volume: 33, Muted: true }, $"{g.Volume} {g.Muted}");
        await api.SetGroupAsync(groupId, volume: 150, muted: false);
        g = (await api.StateAsync()).Groups.Single(x => x.Id == groupId);
        Check(g is { Volume: 150, Muted: false }, $"{g.Volume} {g.Muted}");
    });

    await Test("live: output stays muted at 0 %", async () =>
    {
        await api.SetOutputAsync(output, volume: 0, muted: true);
        var o = (await api.StateAsync()).Outputs.Single(x => x.Name == output);
        Check(o is { Master: 0, Muted: true }, $"{o.Master} {o.Muted}");
    });

    await Test("live: errors carry the mixer's message", async () =>
    {
        try
        {
            await api.SetGroupAsync(999999, volume: 10);
            throw new InvalidOperationException("no error");
        }
        catch (MixerException e)
        {
            Check(e.Status == 404 && e.Message.Length > 0, $"{e.Status} {e.Message}");
        }
    });

    await Test("live: scenes", async () =>
    {
        Check((await api.ScenesAsync()).Contains(scene), "the saved scene is listed");
        await api.ApplySceneAsync(scene);
    });

    await Test("live: the state stream follows changes", async () =>
    {
        await using var stream = new StateStream(port);
        MixerState? last = null;
        var connected = false;
        stream.StateReceived += s => Volatile.Write(ref last, s);
        stream.ConnectionChanged += up => connected = up;
        stream.Start();
        await Eventually(() => Task.FromResult(connected && Volatile.Read(ref last) is not null), "first state");
        await api.SetGroupAsync(groupId, volume: 44);
        await Eventually(() => Task.FromResult(
            Volatile.Read(ref last)?.Groups.FirstOrDefault(g => g.Id == groupId)?.Volume == 44), "the change arrives");
    });

    await Test("live: coalesced writes end on the last value", async () =>
    {
        var writes = new LatestWins();
        for (var v = 0; v <= 100; v++)
        {
            var value = v;
            writes.Submit("group", () => api.SetGroupAsync(groupId, volume: value));
        }
        await Eventually(async () => (await api.StateAsync()).Groups.Single(g => g.Id == groupId).Volume == 100,
            "the group ends at 100 %");
    });
}

Console.WriteLine(failures == 0 ? "all passed" : $"{failures} failed");
return failures;
