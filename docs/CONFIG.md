<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio — Configuration Files

Your configuration lives outside the repository, in the user profile. The
repository's `config/` folder only holds examples and starter files.

| Location | What |
|---|---|
| `%APPDATA%\AnniAudio\mixers\main.json` | **Your mixer**: inputs, groups, outputs, levels. Autosaved on every change (if another program holds the file open, the save is retried every 2 s until it works) |
| `%APPDATA%\AnniAudio\scenes\*.json` | Saved scenes |
| `%APPDATA%\AnniAudio\hotkeys.json` | Global hotkeys (optional) |
| `%APPDATA%\AnniAudio\app-rules.json` | Automatic app assignment rules (TUI, and the engine in single-cable mode) |
| `%APPDATA%\AnniAudio\gui.json` | GUI settings (volume keys) |
| `%LOCALAPPDATA%\AnniAudio\logs\mixer.log` | Engine log (rotated) |
| `%LOCALAPPDATA%\AnniAudio\state\` | Machine-local runtime state |
| `%LOCALAPPDATA%\AnniAudio\crashes\` | Crash reports, the newest 10 of each program: `.txt` to read, `.dmp` for a debugger. They stay on this PC. A `.dmp` can hold parts of the engine's memory, an `apiKey` included: look before you send one to somebody |

`ANNIAUDIO_CONFIG_DIR` and `ANNIAUDIO_DATA_DIR` override the two roots
(the test sandbox uses them).

**First run.** Started without a config argument, the engine uses
`mixers\main.json`, and creates an empty mixer there if the file does not exist yet.
(Versions 0.4.0 to 0.13.14 first looked for the config of an even older version inside
the repository, `config\mixers\main.json`, and copied it.)

**Missing devices.** An output or input whose device is not available (for
example unplugged headphones) stays in the config with its settings and shows
status `offline`. That is a normal state, not an error: it is logged once and
not reported as a problem. The engine retries it after 5 s, then with a growing back-off
up to once a minute, and picks it up again when the device returns.

**Parts that cannot be read.** An entry with a field of the wrong type (an
output, input or group, the mic path or single-cable settings; for example
`"volume": "loud"`) is skipped with a warning naming it, and the rest loads.
The next autosave no longer has it, so the file as it was is first copied to
`main.json.unreadable.json` next to it, and an error in the log says so.

The same goes for a whole section that is not a list or an object as it should be
(0.13.15.1).

**Names of outputs.** An output may be written with a part of its device's name, in any
case; a device with exactly that name comes first. It gets the device's full name when it is opened, and so do the groups and the mic
path that use it. A group forgets an output that is not in `outputs` (0.13.15.1).

**Numbers that fit nothing.** An input or group whose `id` is missing, not a whole number
or out of range gets a new one, and an input id in a group that no input has is left out
(0.13.14).

**A file that cannot be read at all** (not JSON: an edit by hand gone wrong, a
disk fault). Every autosave also copies the file it wrote to `main.json.bak`.
When `main.json` is not readable JSON at startup, the engine copies it to
`main.json.unreadable.json`, starts from `main.json.bak` (the last state it
saved), or from an empty mixer when there is no good copy, and writes that to
`main.json`. It used to refuse to start, again and again under the watchdog.
This only applies to the file the engine autosaves to; an example config
(`config/mixers/default.json`) that is not JSON still stops it.

Both cases are logged as errors and listed in `problems` of `GET /api/health`
until the engine restarts, so a client can show that something was replaced.

**Saving.** The engine writes `main.json.tmp`, has Windows put it on the disk
(0.13.14) and renames it over `main.json`, so a crash or power cut in the middle
never leaves a half-written config: the last complete save stays. Scenes and
presets are saved the same way.

## Example mixer config

`config/mixers/default.json`: three inputs, each in its own group, on one output. Starting
the engine with it (`anniaudio-engine mixer config\mixers\default.json`) loads it but
autosaves to your `main.json`, **replacing what is there**; the example stays untouched.

A mixer JSON file has these top-level fields:

- `controlPort` (uint16, optional) — TCP port for the local control API. Default `8850`; `0` switches the API off. Anything that is not a port is reported and the default used (0.13.15.1).
- `bindAddress` (string, optional) — IP address the control API binds to. Default `127.0.0.1` (loopback only). Set to `0.0.0.0` to listen on all interfaces (LAN). Anything other than loopback needs an `apiKey`: without one the engine stays on `127.0.0.1` and reports it as a problem (0.13.11). It does the same for an address this PC does not have when it starts, for example of a network that is not connected yet (0.13.15.1).
- `apiKey` (string, optional) — secret key. If non-empty, every API request (HTTP, SSE and WebSocket) must include an `X-API-Key` header matching this value. Empty means no authentication.
- `allowedOrigins` (array of strings, optional) — web pages that may use the control API, by origin: `["http://localhost:5199"]`. Empty by default: no web page may, not even a local one (0.13.11). Stop the mixer before editing the file; it writes its own copy while it runs.
- `running` (bool, runtime) — whether the matrix was running when the snapshot was taken.
- `inputs` (array) — input sources.
- `groups` (array) — mix buses / virtual cables.
- `outputs` (array) — render endpoints.
- `singleCable` (object, optional) — single-cable mode: `device` (render endpoint
  name of the cable every app plays into; empty = off), `defaultGroup` (group for
  apps no app rule names), `restoreDefault` (the Windows default output from
  before, for switching back) and `keepDefault` (boolean, default `true`: take
  the Windows default back to the cable when it moves away; 0.13.8). See
  [single-cable mode](#single-cable-mode).
- `micPath` (object, optional) — the mic path: `group` (the mic group; empty =
  off), `output` (the cable's playback side, a mixer output), `capture` (its
  recording side, which apps select as their microphone) and `restoreDefault`
  (the default recording device from before). See [mic path](#mic-path).
- `autoOutput` (object, optional) — `order`: the devices the automatic output
  follows, the most recently connected first (kept up to date by the mixer).
  See [`outputs` schema](#outputs-schema).

### `inputs` schema

Each element is an `InputConfig`:

```json
{
  "id": 1,
  "name": "Microphone",
  "type": "device",
  "source": "Microphone (Blue Yeti)",
  "denoise": false,
  "eqPreset": "",
  "spatial": false,
  "azimuth": 0.0,
  "elevation": 0.0,
  "hrtfPath": "",
  "peak": 0.0,
  "rms": 0.0
}
```

- `id` (uint32) — stable input identifier. Auto-assigned if omitted on load.
- `name` (string) — display name.
- `type` (string) — `"device"` (WASAPI endpoint or loopback) or `"application"` (one app, captured via process loopback).
- `source` (string) — for a device, the endpoint name. For an application, its executable name (`"spotify.exe"`): the input follows the app across restarts and is offline while it is not running. A decimal process ID still works and captures exactly that process. Configs from before 0.7.0 stored process IDs; they are converted to the exe name on load (from the running process, or from an input named after its exe).
- `denoise` (bool, default `false`) — RNNoise suppression (only effective at 48 kHz capture).
- `volume` (float, default `100.0`) and `muted` (bool, default `false`) — the
  input's own level (0–200 %) into every group it feeds, after its DSP: per-app
  volume for an application input. The meters show the level after it.
- `eqPreset` (string, default `""`) — `"voice"` enables the built-in voice EQ; empty is off.
- `spatial` (bool, default `false`) — HRTF binaural spatialization.
- `azimuth` (float, default `0.0`) — 0 = front, +90 = left, -90 = right.
- `elevation` (float, default `0.0`) — 0 = ear level, +90 = above.
- `hrtfPath` (string, default `""`) — path to a SOFA HRTF dataset. Empty means the bundled MIT KEMAR dataset (`assets/hrtf/mit_kemar.sofa`). Changing this restarts the input.
- `peak` / `rms` (float, runtime) — post-fader levels written by the audio thread.

### `groups` schema

Each element is a `GroupConfig`:

```json
{
  "id": 1,
  "name": "Music",
  "color": "#3b82f6",
  "cable": "Music (Virtual Audio Cable)",
  "inputIds": [1, 2],
  "outputIds": ["Speakers (Realtek(R) Audio)"],
  "outputGains": { "Speakers (Realtek(R) Audio)": 100.0 },
  "volume": 100.0,
  "muted": false,
  "knobIndex": null,
  "peak": 0.0,
  "rms": 0.0
}
```

- `id` (uint32) — stable group identifier. Auto-assigned if omitted on load.
- `name` (string) — display name.
- `color` (string, default `"#3b82f6"`) — UI colour.
- `cable` — removed in 0.13.3 (a group's own cable, apps moved onto it by
  Windows per-app routing). An older config still loads: the field is ignored,
  logged once per group and not written back. Apps join groups through
  [single-cable mode](#single-cable-mode); a group plays into a cable by
  naming it in `outputIds`.
- `inputIds` (array of uint32) — inputs summed into this group.
- `outputIds` (array of string) — render outputs this group feeds.
- `outputGains` (object, default `{}`) — output-name → send-gain percent. `100` = unity. Missing outputs default to `100`.
- `volume` (float, default `100.0`) — group fader percent.
- `muted` (bool, default `false`).
- `knobIndex` (int or `null`, optional) — optional physical controller binding (e.g. Loupedeck dial).
- `peak` / `rms` (float, runtime) — group post-fader levels.

### `outputs` schema

The **automatic output** is an output named `Automatic output`: it plays on the
headphones or speakers connected most recently, the way Windows follows plugging
and Bluetooth. A device that connects goes to the front of its order; when it
goes away (unplugged, Bluetooth off) the one before takes over within about 2 s.
Virtual cables (and any root-enumerated virtual driver) and Bluetooth
"Hands-Free" endpoints are never used. A display (HDMI/DisplayPort: a monitor
or TV turning on) joins at the back instead of taking over, so it only plays
when nothing else is there. On the first start the order begins with the
Windows default output. Groups, send gains, latency and Windows-volume settings
belong to the output, not the device; it follows the Windows volume of the
device it is on. Switching devices reopens the output (a short gap).

Each element is an `OutputSnapshot`:

```json
{
  "name": "Speakers (Realtek(R) Audio)",
  "master": 100.0,
  "muted": false,
  "windowsVolume": true,
  "latencyMs": 0,
  "groupIds": [1, 2],
  "masterPeak": 0.0,
  "masterRms": 0.0
}
```

- `name` (string) — endpoint name; also serves as the stable identifier.
  `Automatic output` is the automatic output (below); the API also reports
  `device`, the device an output plays on.
- `master` (float, default `100.0`) — output master volume percent.
- `muted` (bool, default `false`).
- `windowsVolume` (bool, default `true`) — the output follows its device's
  Windows volume and mute: the mixer's slider *is* the Windows volume (0–100 %),
  in both directions. `master`/`muted` then only record the last level seen;
  loading the config never changes a Windows volume. Set `false` for the
  engine's own gain (0–200 %, applied before Windows' volume). A mixer started
  with `--no-windows-volume` (sandboxes, tests) treats every output as `false`
  but keeps the setting. The API also reports `windowsVolumeActive`: whether
  the output follows Windows right now.
- `latencyMs` (int, default `0`) — how much audio the output keeps queued at the
  device. `0` is automatic, the lowest that works: two device periods (20 ms
  with Windows' usual 10 ms period), plus one period after each glitch (the
  device running dry), up to 50 ms. A device that offers short periods (about
  3 ms; many USB interfaces and laptop chips) gets them and queues its whole
  small buffer, about two periods — but only while it keeps time: the mixer
  compares its play position with the system clock, and one that runs more
  than 0.1 % off (some virtual cable drivers do with short periods) or keeps
  glitching is reopened with its normal period for the rest of the run.
  10–200 keeps that much (never less than two device periods); 200 is the
  whole device buffer, the most robust and the latest. Below 100 ms each source
  also keeps less audio waiting (10 ms instead of 20; a recording device with
  short periods, about 5). The API reports what is measured: `bufferMs`
  (queued at the device), `sourceMs` (waiting at the sources, on average),
  `driftPpm` (the clock correction, see below), `periodMs` / `shortPeriod`
  (the device period in use) and, since the output started, `glitches` (the
  device ran dry: audible gaps) and `underruns` (a source ran dry and was
  waited for). Until 0.9 the default was the whole 200 ms buffer; 0.10 used
  30 ms.

  The devices a mixer captures from and plays to run on their own clocks, which
  differ by up to a few hundred parts per million. The mixer plays each source
  slightly faster or slower to keep its waiting audio on target (a resampler,
  within ±2000 ppm: inaudible), so nothing drifts, piles up or runs dry. A
  source that stops (an app goes quiet) is waited for, and when a packet comes
  late the source keeps a few ms more in hand from then on. Only after a long
  stall, such as sleep and resume, does the mixer skip ahead.

  `pathMs` (runtime) is the whole delay inside Windows, measured rather than
  added up: from the moment a source's audio was recorded (the capture
  device's packet timestamps) to the moment this device plays it (its play
  position), for the slowest source. It includes Windows' audio engine and the
  driver, so it is more than `bufferMs` + `sourceMs`. What happens after the
  driver (a Bluetooth link, the speaker, a TV's picture processing) is not in
  it: the sound test (`POST /api/outputs/sound-test`, TUI `T`) measures that
  with a mic and keeps the result as `soundTest`.
- `groupIds` (array of uint32, runtime) — groups currently feeding this output.
- `masterPeak` / `masterRms` (float, runtime) — output post-master levels.

---

## Scenes (`%APPDATA%\AnniAudio\scenes\`)

Named level overlays saved at runtime. Each scene stores group volumes/mutes,
send gains, and output masters/mutes. Applied via the TUI `S` key or
`POST /api/scenes/apply`.

Scenes are stored next to the mixer config's `mixers\` folder, so a config
loaded from elsewhere (a sandbox) keeps its own scenes.

---

## App rules (`%APPDATA%\AnniAudio\app-rules.json`)

Application assignment rules, used by the TUI (new apps on the default device)
and by the engine in single-cable mode. Until the TUI first saves a rule, the
starter file `config/app-rules.json` from the repository is used. The engine
re-reads the file when it changes.

```json
{
  "rules": [
    { "match": "Spotify.exe", "group": "Music" }
  ],
  "ignore": [ "Chrome.exe" ]
}
```

- `rules`: `match` supports `*` and `?` wildcards against the executable name
  (case-insensitive). In single-cable mode the engine puts matching apps in the
  named group; without it, the TUI's `n` offers it for apps on the default
  output.
- `ignore`: apps with these executable names are left alone (in single-cable
  mode they stay silent).

## Single-cable mode

Every app plays into **one** silent output (a virtual cable nobody listens
to) that is the Windows default. The
mixer captures each app by process loopback and plays it through its group, so
each app is heard once, and no per-app routing or app restarts are needed.

Turn it on in the TUI with `O`, or with `PUT /api/single-cable`. The engine
then checks every 2 s for apps playing on the cable that no application input
follows yet, and adds each one to its rule's group, else to the default group.
An app is added once: after that, the input follows it by exe name (it shows
`offline` while the app is closed), and moving or deleting it is up to you (a
deleted one is added again the next time it plays).

**Keeping the cable the default** (`keepDefault`, on by default, 0.13.8).
When the Windows default moves away from the cable (headphones plugged in, a
driver, another program), apps play past the mixer. Once the cable has been
the default (or, since 0.13.9, when the config is loaded at startup with
the setting on: after a restart or a reboot the default may already have
moved), the engine sets it back within 2 s, logs it and the TUI says so;
if the default had none to go back to, `restoreDefault` is filled in with the
device it replaced. A cable that never was the default (you declined making
it one) is left alone. If the default moves away again within 30 s of a
take-back, something is fighting it (you, or another program): the engine
stops, logs a warning and reports it in `/api/health` `problems` until the
cable is the default again or the setting changes. A test or sandbox mixer
(`--no-default-changes`) never changes it.

Limits: an app set to a fixed output device (not "Default") does not play into
the cable; exclusive-mode streams cannot be captured; and the cable must not be
a mixer output. AnniAudio's own programs (`anniaudio-*.exe`) are never added.

## Mic path

The mixer cleans up your mic (an input with `denoise` and the `voice` EQ) and
plays it, through a group, into a virtual cable. The cable's recording side is
then a microphone that Discord, Teams, OBS or any other app can select. Set it
up in the TUI with `P`, or with `PUT /api/mic-path`:

- **Cable:** a second cable line (e.g. "Line 2"), not the single cable. With
  Virtual Audio Cable both sides have the same name; with VB-Cable they are
  "CABLE Input" (playback) and "CABLE Output" (recording).
- **Latency:** the cable output keeps its latency setting; automatic (`0`) is
  the lowest that works. Until 0.10.1 the mic path set 30 ms on it; set `0`
  (TUI `L`) on such a cable to get automatic. Clock drift between the mic and
  the cable is corrected without skips (see `latencyMs` above).
- **Default recording device:** on the live mixer, `P` offers to make the
  cable's recording side the Windows default (every role) and remembers the old
  one for switching back. Apps with a mic chosen by name keep it.
- The mic group should not also play on your headphones, unless you want to
  hear yourself (`alsoTo` in the status lists such outputs).
- **Check:** while the mic path is on, the engine also reads the cable's
  recording side (in shared mode: apps keep using it) and compares its level with
  what it sends. The status reports `signal: ok` when your voice comes out where
  apps read it, and a problem when it goes in but does not come out.

---

## EQ presets (`config/presets/`)

> **Current status:** the `eqPreset` input field only wires to the built-in `"voice"` preset in the engine. The files in `config/presets/` are kept as a future named-preset format and are not loaded automatically yet.

A preset file is a JSON object with a `description` and a list of `bands`:

```json
{
  "description": "Cut rumble and harshness for voice chat / calls.",
  "bands": [
    { "type": "highpass", "freq": 100,  "gain_db": 0, "q": 0.707 },
    { "type": "peak",    "freq": 250,  "gain_db": -3, "q": 1.0 },
    { "type": "peak",    "freq": 4000, "gain_db": 2,  "q": 1.4 }
  ]
}
```

Supported types: `peak`, `lowpass`, `highpass`, `lowshelf`, `highshelf`, `notch`, `allpass`.

---

## Virtual driver (`config/cables.json`)

Defines the virtual cables the driver creates. Copy from `config/cables.json.example`.

```json
{
  "schema_version": 1,
  "cables": [
    {
      "id": 1,
      "name": "AnniAudio Cable 1",
      "enabled": true,
      "hw_id": "ROOT\\AnniAudioCable",
      "endpoint_name": "AnniAudio Cable 1"
    }
  ],
  "settings": {
    "default_sample_rate": 48000,
    "default_bit_depth": 32,
    "default_channels": 2,
    "allow_96k": true
  }
}
```

`driver/tools/generate-inf.ps1` parses only `id`, `name`, `enabled`, `hw_id`, and
`endpoint_name` (defaulting `endpoint_name` to `name`). The `settings` object is
present in the example but is not currently used by the generator.

---

## GUI settings (`%APPDATA%\AnniAudio\gui.json`)

The GUI's own settings, written when they change (tray menu, Ctrl + volume
key). Optional; a missing or broken file means the defaults.

| Key | Default | What |
|---|---|---|
| `volumeKeys.enabled` | `true` | The volume keys control a group while the GUI runs |
| `volumeKeys.target` | first group | The group they control (by name), or `"windows"` |
| `volumeKeys.step` | `2` | Percent per press |
| `volumeKeys.followFocusedApp` | `false` | Control the group of the app in front, when it is in one |

See `docs/GUI.md` (Volume keys).

## Global hotkeys (`%APPDATA%\AnniAudio\hotkeys.json`)

`anniaudio-engine mixer` loads `hotkeys.json` from the config root, next to the `mixers\` folder
(`%APPDATA%\AnniAudio\hotkeys.json` for your own mixer).
The file is optional; if it is missing, no hotkeys are registered. Copy
`config/hotkeys.example.json` to `%APPDATA%\AnniAudio\hotkeys.json` and edit the bindings.

```json
{
  "hotkeys": [
    { "keys": "Ctrl+Alt+M",    "action": "toggle_group_mute",    "group": "Music" },
    { "keys": "Ctrl+Alt+Plus",  "action": "nudge_group_volume",   "group": "Music", "delta": 5 },
    { "keys": "Ctrl+Alt+Minus", "action": "nudge_group_volume",   "group": "Music", "delta": -5 },
    { "keys": "Ctrl+Shift+M",  "action": "toggle_output_mute",   "output": "Speakers (Realtek(R) Audio)" },
    { "keys": "Ctrl+Shift+Plus",  "action": "nudge_output_volume",  "output": "Speakers", "delta": 5 },
    { "keys": "Ctrl+Shift+Minus", "action": "nudge_output_volume",  "output": "Speakers", "delta": -5 },
    { "keys": "Ctrl+Alt+Left",  "action": "nudge_input_azimuth",  "input": "Microphone", "delta": -10 },
    { "keys": "Ctrl+Alt+Right", "action": "nudge_input_azimuth",  "input": "Microphone", "delta": 10 }
  ]
}
```

Supported actions:

| Action | Fields | Description |
|---|---|---|
| `toggle_group_mute` | `group` (name) | Toggle mute on the named group. |
| `nudge_group_volume` | `group`, `delta` | Adjust group volume by `delta` percent (clamped 0–200). |
| `toggle_output_mute` | `output` (name) | Toggle mute on the named output. |
| `nudge_output_volume` | `output`, `delta` | Adjust output master by `delta` percent (clamped 0–200). |
| `nudge_input_azimuth` | `input` (name), `delta` | Adjust the named input's HRTF azimuth by `delta` degrees. |
| `set_input_direction` | `input`, `delta` | Set the named input's azimuth to `delta` degrees. |

Key names: `a`–`z`, `0`–`9`, `f1`–`f24`, `space`, `tab`, `enter`, `esc`,
`backspace`, `delete`, `insert`, `home`, `end`, `pageup`, `pagedown`, `up`,
`down`, `left`, `right`, `plus` (main keyboard), `minus` (main keyboard),
`add` / `subtract` (numpad), `volume_mute`, `volume_up`, `volume_down`,
`media_next`, `media_prev`, `media_stop`, `media_play_pause`.

Modifiers: `ctrl`, `alt`, `shift`, `win`. Combine with `+`.

---

## Removed: `routed-apps-<port>.json`

Until 0.13.3 the TUI kept `%LOCALAPPDATA%\AnniAudio\state\routed-apps-<port>.json`,
its record of apps moved onto per-group cables. Nothing reads it any more; it
can be deleted.
