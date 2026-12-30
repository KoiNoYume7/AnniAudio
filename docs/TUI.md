<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio TUI

`src/anniaudio` is a [Textual](https://textual.textualize.io/) app built on
`anni.tui.AnniApp`, the shared shell of the Anni projects (`..\Anni`): one window
for both mixing and developing. It is a thin client of the mixer control API
(see `docs/MIXER-CONTROL-API.md`). It never touches audio itself, so it can be
closed and reopened without affecting playback, and it stays in sync with any
other connected client (Loupedeck, CLI, a second TUI).

## Launch

```powershell
.\anniaudio.bat                  # Mixer view, mixer on port 8850
.\anniaudio.bat dev              # same app, opened on the Logs view
.\anniaudio.bat --view engine    # open on another view (mixer logs checks engine events api)
.\anniaudio.bat --port 8851      # another mixer
.\anniaudio.bat check quick      # the quick check while working (about a minute)
.\anniaudio.bat check            # the full check before a commit
.\anniaudio.bat check api tui    # only some suites: lint build gui unit dsp api tui gui-tests
```

The developer zone's commands work without the TUI too (PowerShell, CI); each
does what the Engine view's key does:

```powershell
.\anniaudio.bat build                    # engine, GUI and plugin (or: build engine gui plugin)
.\anniaudio.bat build plugin --no-link   # the plugin without reloading it in Logi Options+
.\anniaudio.bat engine status            # live engine and watchdog pids (also start stop restart)
.\anniaudio.bat gui status               # also start stop restart
.\anniaudio.bat folder                   # list the folders; folder logs opens one in Explorer
.\anniaudio.bat sandbox --from-live      # the TUI on a safe copy of your mixer (see Sandbox)
.\anniaudio.bat hardware-check           # the guided hardware check, in the console
```

The launcher runs from a virtual environment in `.venv` (Python 3.11+). On
first start it creates it and installs the shared Anni package and AnniAudio
into it, both editable. The Anni repository must sit next to this one
(`..\Anni`). By hand:

```powershell
py -3 -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install -e ..\Anni -e .[dev]
.venv\Scripts\python.exe -m anniaudio
```

## Layout

The top bar shows which mixer you control (`LIVE` / `SANDBOX`), whether it is
connected, the engine version and uptime, and a problems pill when inputs or
outputs fail (hover it for the list). The sidebar lists the views and, at the
bottom, the running engine.

| Key | View | What it is for |
|---|---|---|
| `1` | Mixer | Summary cards, groups and outputs with faders and meters, routing, DSP, scenes |
| `2` | Logs | Live mixer log with level / component / text filters, follow, pause, export, and reading `%LOCALAPPDATA%\AnniAudio\logs\mixer.log` directly when the mixer is down |
| `3` | Checks | Run lint, build (engine and GUI), unit, DSP, API, TUI and GUI checks: `c` quick check, `a` full check, `Enter` the selected one; per-test failures, what did not run and why, and full output; rerun failed; cancel |
| `4` | Engine | Engine process info; build; start (under the watchdog, which restarts it after a crash) / stop / restart (asks first: stopping interrupts audio, and the watchdog moves a cable that is the Windows default to a real device until it is back); start a sandbox mixer |
| `5` | Events | What became different in the mixer state, as API clients see it: a volume, a route, a device's status. Meters and measured latencies are left out |
| `6` | API console | Send any request to the current mixer and read the pretty-printed response; snippets for common calls |

Digits switch views unless you are typing in a field. Other keys:

| Key | Action |
|---|---|
| `Ctrl+T` | Switch between the live mixer and the sandbox |
| `F2` / `F3` / `F4` | Next Anni theme / reload palettes / preview palettes |
| `Ctrl+P` | Command palette |
| `q` | Quit |

The theme is shared with the other Anni apps (saved in
`%APPDATA%\Anni\settings.json`). Every colour comes from the active palette:
`app.tcss` uses theme variables only, and meters and faders read the palette
through `widgets/style.py`.

### Sandbox

A sandbox is a separate `anniaudio-engine mixer` process on a free port with an empty
temporary config. It never touches `%APPDATA%\AnniAudio\mixers\main.json` and starts with no
outputs, so nothing is audible until you add one. The API tests use the same
sandbox (outputs muted at 0 %). Assigning new apps (`n` and app rules) and
anything that changes Windows settings (default devices) only happen on the
live mixer.

A sandbox **from the live config** (Engine view `X`, or `anniaudio.bat
sandbox --from-live`) starts from a copy of your `main.json` (read, never
written) and your scenes, to try something on your real setup without
touching it. Its devices are opened for real, so the copy is made safe:
every output muted at 0 %, not following the Windows volume, at 200 ms
latency (a low latency could change the device period the live mixer uses);
one-cable mode and the mic path off (they change Windows default devices);
no control port, bind address, API key or allowed web pages. Inputs, groups, routing, DSP and
levels are kept. The Engine view lists what it changed.

## Developer zone

The **Engine** view (`4`) holds the developer's tools, in rows of buttons
with their keys:

| Row | Keys |
|---|---|
| Build | `b` engine, `g` GUI, `p` plugin (linked and reloaded in Logi Options+). The line above the output shows progress: files compiled, projects done, the current one, errors and warnings (from MSBuild's output; how many files a build compiles is not known beforehand). A build whose output is in use says so: the running mixer locks the engine exe, the GUI its folder (the Checks view marks such a check *blocked* ⊘, not failed) |
| Mixer | `s` start (under the watchdog), `S` stop, `R` restart; stop and restart ask first. Stop asks the engine to shut down; if it has not after 10 s it ends the watchdog first and then the engine (until 0.13.7 it killed the engine alone, and the watchdog started it again) |
| GUI | `u` start (a running one comes forward), `U` quit |
| Sandbox | `x` an empty sandbox, `X` one from the live config (see Sandbox); the same key stops it |
| More | `f` open a folder in Explorer (config, logs, data, build output, repo, GUI build, CMake build), `Ctrl+R` restart the TUI (a fresh interpreter: changed Python code is picked up) |

The panel names the live engine and its watchdog by pid, other engine
processes (sandboxes, tests) and the GUI's processes.

### Hardware check

The **Checks** view's `h` starts the guided hardware check: what no
automatic test can cover (Bluetooth headphones off and on, a call in headset
mode, USB unplugging, sleep and wake, a restart of the Windows audio service),
one step at a time. Each step says what it needs and what to do; for a step
about one device you pick its output first. `Enter` starts the step (the
runner notes how the mixer is now), you do it, `d` says you are done; `s`
skips a step, `Esc` stops. The runner watches the mixer the TUI is pointed at,
**read-only** (state, health, error logs), and judges each expectation
itself: the output goes offline in time, plays again **with every group
routed to it**, the Automatic output follows, the inputs come back, the
engine did not restart, nothing is left failing, nothing logged an error.
Times for coming back count from when you say you are done, so a PC asleep
for an hour is fine. It never plays a sound or changes the mixer. The report
goes to `%LOCALAPPDATA%\AnniAudio\hardware-check\`; its first line says
whether all expectations were met, some were not, a step was stopped before
it was judged, or no step was run at all. The steps are data:
`config/hardware-check.json`. `anniaudio.bat hardware-check` runs the same
check in a console.

## Mixer view keys

`?` shows them grouped by task (move, levels, routing, add and remove, apps,
input sound, scenes, mic and checks), with what the view's words mean. The
screen and the view's key bindings come from the same list
(`views/mixer_keys.py`); a test fails when they differ.

| Key | Action |
|---|---|
| `Tab` | Switch between the groups and outputs panes |
| `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn` | Move |
| `←`/`→`, `+`/`-` | Volume ±5 % (group, output master, or in an expanded group a source or app); `Shift+←`/`→` ±1 % |
| `v` | Type an exact volume (0–200 %) |
| `m` | Mute / unmute (group, output or source) |
| `Enter`/`e` | Expand / collapse a group (shows its inputs) |
| `c` | Connect / disconnect: pick an output for the selected group (or a group for the selected output); `●` marks the connected ones |
| `x` | Send level of a group into one output (e.g. 100 % headphones, 15 % speakers) |
| `g` | New group |
| `r` | Rename group |
| `i` | Add a device source (microphone, cable, or loopback of a render device) |
| `a` | Add an application: pick a running one, or type its exe name (it need not be running) or a PID. An app already in another group is moved |
| `o` | Add an output; the first choice is the `Automatic output`, which plays on the newest connected headphones or speakers (follows plugging and Bluetooth; never a cable) |
| `d`/`Del` | Delete a group / input / output, or unroute an app row |
| `N` / `E` | Denoise (RNNoise) / voice EQ on the selected input row |
| `H` / `Y` | 3D (HRTF) on / aim it (azimuth, optional elevation) |
| `n` | Put newly seen apps in groups (the Groups panel says `N new app(s) · press n`): pick an app, then its group (captured by exe name; the choice is saved as its app rule in `%APPDATA%\AnniAudio\app-rules.json`), or ignore it from now on. When the app plays on a real device, it asks first, since you would hear it twice (directly and through the mixer). Apps that closed or were added with `a` meanwhile leave the list; with nothing waiting it says why |
| `S` / `s` | Scenes / save preset (a name is saved as `<name>.json` next to the live config, in `mixers\`; empty saves the autosave file) |
| `P` | Mic path: pick the cable your processed mic plays into (its recording side is found by name, else asked), the group that carries the mic (or a new `Mic` group) and, for an empty group, the microphone (added with noise removal and voice EQ). On the live mixer it offers to make the cable's recording side the Windows default recording device (and back when turned off) |
| `L` | Output latency: `0` = automatic (the lowest that works: two device periods, more after glitches), or 10–200 ms (200 is the most robust). The detail line shows the setting and device period, the measured time from a source's recording to the device's playback (what is queued at the device and at the sources) and the clock correction |
| `D` | On the `Automatic output`: pick the device it plays on now (it goes to the front of its order; plugging in another device still takes over). Its detail line shows the device it is on |
| `T` | Sound test on the selected output: pick a mic, confirm, and it plays three short chirps at 30 % and times them. Shows the delay after Windows (Bluetooth, the speaker, the mic's own processing) and the total; the detail line keeps the last result. Makes a sound; refused on a muted output |
| `W` | Output: follow the device's Windows volume (the default: the slider is the Windows volume, 0–100 %) or keep an own volume (0–200 %, Windows' level stays where it is). The detail line says which |
| `O` | One-cable (single-cable) mode: pick the cable every app plays into and the default group, or turn it off. Cables come first; a cable that is a mixer output is offered too and its output removed after asking (not the mic path's cable). On the live mixer it offers to make the cable the Windows default output (and back when turned off); it never changes that without asking. Once you agreed, the engine keeps it the default: when something else becomes the default it takes it back and the TUI says so (see `docs/CONFIG.md`, single-cable mode) |
| `R` | Refresh devices and applications |
| `?` | Key help |

A source row's fader is the source's own level into its groups (per-app volume
for an application source).

Groups are listed above outputs. The `●` column shows the connections of the
selection: with a group (or one of its inputs) selected, `●` marks the outputs
it feeds; with an output selected, the groups that feed it. Warnings and
errors from the TUI itself also appear in the Logs view under component `tui`.

**Logs or Events?** Logs is what the engine *writes down*: what it did and why,
including things that change no state (a retry, a refused request), and it is
kept in `mixer.log`. Events is what *became different*, worked out by the TUI
from one state message to the next; it names no reason and is gone when the TUI
closes. "Why did my headset stop?" is a question for Logs; "does the API report
my change?" for Events.

**Speed.** State arrives five times a second, so (0.13.10): the app's reactive
data never repaints the screen by itself (`repaint=False`), a view that is not
on screen draws and polls nothing (`View.showing`, `on_shown` catches up), and
when the TUI is busy it skips to the newest state (`MixerClient._newest`).
`tests/tui/test_speed.py` checks these by counting redraws. Compare Rich
`Text`s with `same_content` (`widgets/steady.py`): `==` ignores their colour.

Which groups are open is remembered per live mixer in
`%LOCALAPPDATA%\AnniAudio\state\settings.json`; a sandbox starts closed. An input
marked *old app cable* is a leftover of the cable-per-group model (removed in
0.13.3): it records a cable, not the app it is named after; `d` removes it.

### What the rows say

Since 0.13.6 every row says whether it is heard, and if not, why
(`views/mixer_text.py`, the same words in the `?` screen):

- **Group, ROUTING column:** the outputs it feeds by their short names
  (`Buds3 Pro`, `Line 2`; the full name when two would look the same), a send
  level other than 100 %, and `(offline)`, `(failing)` or `(muted)` after an
  output that does not play it. `plays nowhere →` when every output is offline
  or failing, `silent →` when every one is muted, `→ not connected (c)` with
  none. Before it: the input count, with `⚠ n failing`, `n not running` (apps
  that are closed) and `n unplugged` (devices). A line too long for the column
  ends in `…`; the details panel has it all.
- **Input row:** `active`, `not running` (an app), `unplugged` (a device),
  `failing: …`, or `not captured: …` with the short reason (`in no group`,
  `no output`, `outputs offline`).
- **Output, STATE column:** `playing`, `not connected` (unplugged; the
  Automatic output says `offline`), `failing: …`, a `MUTED` badge, `no group
  (c)`, and `⚠ mixes 1 of 2 groups` when the engine plays fewer groups than
  are routed to it (`mixingGroups` in the state; that is a bug to report).

Unplugged devices are dimmed and not counted as problems; only real failures
are errors. The panel below the tables shows the selected row in full: for a
group, `not heard anywhere: …` with each output's reason and every input's
state; for an input or output, why it is offline (`'…' is not connected`) or
failed.

Problems the engine worked around at startup (`problems` in `/api/health`,
such as a config it could not read and replaced) show in the sidebar's engine
box, in the Engine view, and once as a notice.

## Mic path

With a mic path (`P`), the INPUTS card shows where the mic goes and whether it
arrives ("mic → Line 2 · signal ok" while you talk, "· quiet" when silent) or
its first problem: no microphone in the group, the cable muted or not
connected, or the mic going into the cable but not coming out of its recording
side. In Discord, Teams or OBS, choose the cable's recording side as
the microphone. See [CONFIG.md](CONFIG.md#mic-path).

## One-cable mode

With one-cable mode on (`O`), the engine puts every app that plays on the
cable into a group by itself (its app rule's group, else the default group), so
`n` has nothing to ask. The APPS PLAYING card shows the mode: the default group
when all is well, else the first problem (the cable is not the Windows default,
or not connected) or how many apps are in no group. See
[CONFIG.md](CONFIG.md#single-cable-mode).

## How apps get into groups

The normal way: **one-cable mode** (`O`). Every app plays into one virtual
cable that nobody hears (the Windows default output), and each app joins a
group as an *application input* captured by its exe name: by its app rule,
else the default group. The input follows the app across restarts: when the
app is closed it shows `offline`, and it picks the app up again when it starts
(the details panel shows the process it is capturing). `a` and `n` add apps
the same way. Without one-cable mode an app also keeps playing on its own
device, so it is heard twice; `n` warns before that.

A group can still play *into* a cable as an output: the mic path does, and a
streamer can record each group's cable as its own track in OBS.

Until 0.13.3 there was a second way: a cable per group, with each app moved
onto it by Windows' per-app routing (the `C` key). It was removed: apps only
moved after a restart, apps running as administrator could not be moved, and
it leaked into the normal way (0.13.2's `n` and `O` bugs). An older config
still loads; a group's own cable is ignored (the engine logs it once).

New apps that play on the default device are matched against
`%APPDATA%\AnniAudio\app-rules.json`: a rule puts them in their group automatically
when the default device is a cable; otherwise
(the app is heard directly) they wait for `n`, like unknown apps.

An input the engine is not capturing shows `not captured: <reason>`; the
details panel says it as a sentence. Elevated processes cannot be routed; that
is reported, not retried.

## Code layout

| Module | Role |
|---|---|
| `client.py` | `MixerClient` (async httpx, SSE with reconnect), `LatestWins` write coalescing |
| `models.py` | Typed, tolerant views of the API JSON |
| `routing.py` | App rules and assigning new apps, the normal way (no UI) |
| `checks.py` | Test/build suites shared by the Checks view and `check` |
| `sandbox.py` | `SandboxMixer` used by tests and the Engine view; the safe copy of the live config |
| `devtools.py` | The developer zone without UI: processes (engine, watchdog, GUI), stopping a mixer with its watchdog, builds and their progress, folders |
| `cli.py` | `python -m anniaudio build/engine/gui/folder/hardware-check` |
| `hardware_check.py`, `hardware_runner.py` | The hardware check's steps (data) and the runner: judging a step from snapshots, the read-only watcher, the report; the screen is `views/hardware.py` |
| `mixer_process.py` | Find / start / kill the live mixer |
| `app.py`, `app.tcss` | `AnniAudioApp` shell: top bar, sidebar, view switching, connection |
| `views/` | One module per view; `base.View` is their common base. The Mixer view is split: `mixer.py` (`MixerView`, the dialogs for groups, inputs, apps and scenes), `mixer_modes.py` (one-cable mode, mic path, latency, sound test, the Automatic output's device), `mixer_tables.py` (tables, details panel, data flow, selection, levels), `mixer_text.py` (no widgets: rows, the overlay, and the words for state) and `mixer_keys.py` (the keys and the `?` screen) |
| `widgets/` | Top bar, sidebar items, metric cards, dialogs; `style.py` holds palette tones, meters and faders |

Tests: `tests/api` (control API against a sandbox) and `tests/tui` (client,
helpers, and the app driven with Textual's Pilot). Run them with `python -m
pytest` from the repo root, or from the Checks view.
