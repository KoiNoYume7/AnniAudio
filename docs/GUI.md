<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The GUI

The AnniAudio window: a WinUI 3 app (C#, .NET 10) for everyday mixing. Like the
TUI and the Loupedeck plugin, it is a client of the
[control API](MIXER-CONTROL-API.md) and never touches audio itself. Since 0.12.0
it has the **simple mode**: groups, outputs, live meters, mute and scenes; since
0.13.0 it lives in the tray, and the volume keys control a group. Full mixer parity
with the TUI (an Advanced view for routing, sends, DSP, apps and the rest) comes in
0.14, and a setup wizard before 1.0. Developer views stay in the TUI.

```powershell
.\anniaudio-gui.bat              # opens it; builds it on first start (.NET 10 SDK)
.\anniaudio-gui.bat --port 8851  # another mixer
```

The mixer has to run (`.\start-mixer.bat`, or the TUI's Engine view). If it
doesn't, the window says so and connects by itself once it does.

## Tray and background

AnniAudio keeps an icon in the notification area while it runs:

- **Click** opens the window. **Right-click** shows a menu: *Open AnniAudio*,
  *Scenes* (apply one), *Copy diagnostics*, *Quit (the mixer keeps running)*.
- **Closing the window hides it**; the icon stays (the first time, Windows
  shows a note saying so). Only *Quit* ends the GUI. The mixer is a separate
  program and keeps playing either way.
- Hidden, the GUI drops its live connection and costs nothing; it reconnects
  when the window opens.
- **One GUI per mixer port.** Starting it again opens the running one's window.
- **At logon:** `install-autostart.bat` starts the mixer and, if the GUI is
  built, the GUI hidden in the tray (`--background`). Run it again after
  building the GUI for the first time.

## Volume keys

While the GUI runs (also hidden in the tray), the keyboard's volume keys
control a **group** instead of the Windows volume, and a small overlay at the
bottom of the screen shows which group and its level:

- **Volume up / down** move the group in 2 % steps, up to 100 % (a group set
  higher by hand stays reachable). Turning it up unmutes. **Mute** toggles the
  group's mute.
- **Ctrl + volume key** switches what the keys control: the groups in mixer
  order, then *Windows (as usual)*, then round again (Ctrl + down goes back).
  The choice is remembered.
- The tray menu's *Volume keys* submenu picks the group directly, and has
  *Follow the app in front* (the keys control the group of the app in the
  foreground, when it is in one; otherwise the chosen group) and *Off*.
- **Windows keeps the keys** when they are set to Windows or off, when the
  mixer isn't running, or when it has no groups. Without a choice, the keys
  control the first group.

The keys are caught with a low-level keyboard hook on its own thread, which
answers at once from what it knows (the mixer's state, polled every 3 s); the
change itself happens on a worker. Keys pressed quickly add up. Windows does
not pass keys to the hook while an app running as administrator is in front;
the keys then work as in Windows.

The settings are in `%APPDATA%\AnniAudio\gui.json` (`ANNIAUDIO_CONFIG_DIR`
overrides the folder):

```json
{ "volumeKeys": { "enabled": true, "target": "Music", "step": 2, "followFocusedApp": false } }
```

`target` is a group name or `"windows"`; missing means the first group.

## Copy diagnostics

When something goes wrong, *Copy diagnostics* (top right, on the "mixer isn't
running" warning, and in the tray menu) puts a report on the clipboard, ready
to paste into a message, and saves it as
`%LOCALAPPDATA%\AnniAudio\diagnostics\anniaudio-diagnostics-<time>.md`
(*Show the file* opens the folder). It contains:

- the GUI, Windows and .NET versions and the mixer's port;
- the mixer's health, state, audio devices, apps playing audio and scenes
  (as the API returns them);
- the mixer's last 400 log entries, and the last 200 lines of the watchdog log;
  when the mixer isn't running, the last 200 lines of `mixer.log` instead.

Nothing is sent anywhere: the user decides who gets it. It names devices and
apps, so it says so.

## What you see

| Part | What it does |
|---|---|
| Title bar | The connection: green *Connected · version*, amber *Connecting…*, red *Mixer not running* |
| Problems | An amber bar when the mixer reports a problem (`/api/health` `problems`: a config it had to repair, one-cable mode unable to keep the cable the default), with *Copy diagnostics*. Read on connecting and every 10 s (0.13.9) |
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
| `gui/AnniAudio.Gui/Shell/` | Windows integration without extra packages: `TrayIcon` (Shell_NotifyIcon through a subclass of the window, native menu) and `SingleInstance` (named mutex and events per port: show, quit) |
| `gui/AnniAudio.Gui/Diagnostics.cs` | The diagnostics report |
| `assets/anniaudio.ico` | The app icon (three faders on blue), drawn by `tools/make_icon.py`: change the script, not the file |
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
| `--background` | Start hidden in the tray (the logon start). If a GUI already runs for the port, just exit |
| `--quit` | Ask the GUI running for the port to quit (tests; later the installer) |
| `--diagnostics out.md` | Write the diagnostics report and exit, without a window |
| `--simulate-keys up,ctrl+down,mute` | Handle these volume keys as if pressed, against the port's mixer, and exit; `--focused-exe app.exe` sets the app in front. The keyboard is not touched (tests) |
| `--screenshot-overlay out.png` | Render the volume overlay for the first group of `--state-file` (Windows without one) off-screen and exit |

## Tests

`tests/gui` (the `gui-tests` check suite) runs against a sandbox mixer with a
muted output at 0 %:

- `test_client.py` runs `AnniAudio.Client.Tests.exe`: parsing, meters,
  coalescing, errors, and against the sandbox the calls, the state stream and
  coalesced writes. The output stays muted at 0 %.
- `test_gui.py` renders the window with `--screenshot` against the sandbox,
  with no mixer, and from a state file, and checks the rows it showed.
- `test_shell.py`: one GUI per port, `--quit`, the diagnostics report (with and
  without a mixer) and the icon. Background starts show a tray icon for a
  moment and always end through `--quit`.
- `test_volume_keys.py`: keys through `--simulate-keys` against the sandbox
  (steps, mute, Ctrl switching and the saved choice, following an app, no
  mixer) and the overlay screenshot. Settings go to a temporary
  `ANNIAUDIO_CONFIG_DIR`. Tests never press real keys. The rules themselves
  are in `VolumeKeyLogic` (shared client) with offline tests.

`ANNI_GUI` points the tests at a GUI built elsewhere.

Build first: `.\anniaudio.bat check gui` (or `dotnet build gui/AnniAudio.slnx
-c Release`); the tests skip while the GUI isn't built.
