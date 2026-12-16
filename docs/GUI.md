<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The GUI

The AnniAudio window: a WinUI 3 app (C#, .NET 10) for everyday mixing. Like the
TUI and the Loupedeck plugin, it is a client of the
[control API](MIXER-CONTROL-API.md) and never touches audio itself. Since 0.12.0
it has the **simple mode**: groups, outputs, live meters, mute and scenes. Tray,
volume keys and the setup wizard come in 0.13; full mixer parity with the TUI
(an Advanced view for routing, sends, DSP, apps and the rest) in 0.14, before
1.0. Developer views stay in the TUI.

```powershell
.\anniaudio-gui.bat              # opens it; builds it on first start (.NET 10 SDK)
.\anniaudio-gui.bat --port 8851  # another mixer
```

The mixer has to run (`.\start-mixer.bat`, or the TUI's Engine view). If it
doesn't, the window says so and connects by itself once it does.

## What you see

| Part | What it does |
|---|---|
| Title bar | The connection: green *Connected · version*, amber *Connecting…*, red *Mixer not running* |
| Scenes | One button per saved scene; a click applies it (`POST /api/scenes/apply`). Refreshed every 10 s |
| Groups | One row per group: icon in the group's colour, the sources feeding it, fader (0–200 %), meter, mute |
| Outputs | One row per output: the device and its state (*Playing*, *Ready*, *Not connected*), fader, meter, mute. An output that follows Windows' volume ends at 100 %. The Automatic output shows the device it plays on. Outputs that aren't connected are dimmed |

Meters use the same dB scale as the TUI (-60 dB empty, 0 dB full) with a quick
rise and a slower fall. A muted row's fader and meter are dimmed.

Groups and outputs are created in the TUI for now; the GUI shows an empty state
until there are some.

## How it works

| Path | What |
|---|---|
| `gui/AnniAudio.Client/` | The shared C# API client (`net10.0`, no UI): models (`MixerState`, `MixerGroup`, ...), `MixerApi` (one call per request, errors as `MixerException` with the mixer's message), `StateStream` (the WebSocket `/api/ws`, reconnecting every 1–5 s), `LatestWins` (coalesced writes: one request in flight per target, only the newest value next). The Loupedeck plugin uses it too |
| `gui/AnniAudio.Gui/` | The app: `MainWindow.xaml` (layout, one row template for groups and outputs), `ViewModels/` (`MainViewModel` reconciles rows with each state; `ChannelViewModel` holds a value the user set for 1.5 s against older states still arriving), `Strings/en-US/Resources.resw` (every UI string, for translations) |
| `gui/AnniAudio.Client.Tests/` | Test program for the client: offline tests always, live ones against a sandbox mixer (`tests/gui` runs it) |
| `gui/AnniAudio.slnx` | Builds all three: `dotnet build gui/AnniAudio.slnx -c Release` |

The app is unpackaged and carries the Windows App SDK runtime with it
(self-contained), so it runs without installing anything else. It follows the
Windows light/dark theme and accent colour, and uses Mica.

### Command line

| Option | What |
|---|---|
| `--port N` | The mixer's control port (default 8850) |
| `--api-key KEY` | For a mixer with an `apiKey` |
| `--theme light\|dark` | Override the Windows theme |
| `--state-file state.json` | Show a fixed state (the `/api/state` format plus an optional `scenes` list) instead of a mixer: for design work and tests. Nothing is sent anywhere |
| `--screenshot out.png` | Render the window once off-screen, without taking the focus, save it as PNG plus `out.json` (the rows shown), and exit. The GUI tests use this |

## Tests

`tests/gui` (the `gui-tests` check suite) runs against a sandbox mixer with a
muted output at 0 %:

- `test_client.py` runs `AnniAudio.Client.Tests.exe`: parsing, meters,
  coalescing, errors, and against the sandbox the calls, the state stream and
  coalesced writes. The output stays muted at 0 %.
- `test_gui.py` renders the window with `--screenshot` against the sandbox,
  with no mixer, and from a state file, and checks the rows it showed.

Build first: `.\anniaudio.bat check gui` (or `dotnet build gui/AnniAudio.slnx
-c Release`); the tests skip while the GUI isn't built.
