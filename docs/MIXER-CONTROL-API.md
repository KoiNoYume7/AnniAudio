<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio — Mixer Control API

The mixer (`anniaudio-engine mixer`) exposes an HTTP+SSE control API (default `127.0.0.1:8850`).
Any client — the Textual TUI, the Loupedeck plugin, the `anniaudioctl` standalone CLI,
a future graphical UI, or a manual `curl` script — is just another consumer of this API.
The bind address and API key are configurable in the mixer JSON (`bindAddress`, `apiKey`);
This supersedes the earlier MIDI-CC-binding approach that lived directly inside
`cmdMixer`.

## Who may use it

| Who | Allowed |
|---|---|
| Programs on this PC (TUI, GUI, plugin, CLI, `curl`) | yes, without a key |
| Web pages, also local ones (`http://localhost:...`) | only when their origin is listed in `allowedOrigins` (config, empty by default) |
| Other devices on the network | only with a `bindAddress` they can reach **and** an `apiKey` |

Until 0.13.11 every website open in a browser on this PC could change the mixer,
read its log and stop it. A request is refused with `403` when it carries an
`Origin` that is not listed, when the browser marks it as coming from a page
(`Sec-Fetch-Site: cross-site` or `same-site`), or, without a key, when its `Host`
is a name other than `localhost` or a loopback address (DNS rebinding). The same
goes for `/api/ws`. A listed page gets the CORS headers it needs. The rules are in
`engine/server/ApiAccess.cpp`.

If `apiKey` is set in the mixer config, every request must include the header:

```
X-API-Key: <apiKey>
```

`anniaudioctl` accepts `--api-key <key>` for this. Requests without a matching
key are rejected with `401 Unauthorized`. The same header must be sent during the
WebSocket handshake (`/api/ws`). Binding to `0.0.0.0` (or any non-loopback
address) without an `apiKey` is not done: the engine runs, listens on
`127.0.0.1` only and says so in `problems` (`/api/health`).

---

## Why not MIDI-in-the-mixer-config

The first pass wired MIDI CC/note messages directly into `anniaudio-engine mixer` (a
`"midi"` block in the mixer JSON, parsed and bound to mixer controls at startup).
It worked, but it was the wrong shape:

- It only worked while `anniaudio-engine mixer` itself was running with stdin attached —
  no GUI, no multi-client access, no way for a Logitech/Loupedeck **plugin** (which
  runs inside the Logi Plugin Service host process, not as a child of
  `anniaudio-engine`) to participate.
- MIDI CC numbers are not a stable, discoverable protocol — every user has to go
  run a separate "monitor raw MIDI" tool and hand-edit numbers into JSON.
- It coupled a specific input device's protocol (MIDI) to the mixer's core, when
  the mixer should not need to know anything about *what* controls it.

The correct shape: the mixer exposes a **generic control API**. Anything — a
graphical UI, a Loupedeck plugin, a future physical device, our own CLI — becomes
just another client of that API. `anniaudio-engine midi` remains as a small standalone
diagnostic (list MIDI devices, print raw messages) with no special relationship to
the mixer.

---

## Design Principles

Same principles as `docs/ARCHITECTURE.md`, applied to this layer specifically:

**API-first.** The TUI and the Loupedeck plugin are equally "just clients."
Nothing the TUI can do is unavailable to the API, and vice versa.

**Loopback by default, opt-in LAN with auth.** The control server binds to
`127.0.0.1` by default. `bindAddress` can be set to `0.0.0.0` (or a specific interface)
to allow LAN access, which needs an `apiKey` (without one it stays on `127.0.0.1`). When
`apiKey` is set, every request must carry an `X-API-Key` header matching it; the
pre-routing handler rejects mismatches with `401`.

**Never glitch audio for a control-plane operation.** Adjusting master/group volume
or mute is lock-free and glitch-free (`std::atomic<float>`/`std::atomic<bool>`,
read directly by the audio thread). Adding, removing, renaming, or re-sourcing an
input or group is a *structural* change handled on the control thread; it never
causes a dropout on any *other* input's audio or on the render output.

**IDs, not positions.** A group's index in a list is not a safe identifier once
groups can be added or removed while running. Every input and group gets a stable,
opaque, monotonically increasing `id` at creation time. All control-API and public
`AudioMixerMatrix` calls address inputs and groups by `id`.

---

## Threading model: seamless structural changes

The audio graph is decoupled by ring buffers:

- Each `InputProcessor` writes its processed 48 kHz stereo signal to a
  `MultiReaderRingBuffer`.
- Each `GroupBus` (one per group+output pair) reads from each input's ring with its
  own cursor; `readOrSilence()` never blocks and silence-pads if an input is
  momentarily behind.
- Each `OutputMixer` render thread calls `GroupBus::mix()` into a scratch buffer,
  sums the results, applies master volume/mute, and writes to the render device.

This means the render output is already immune to hiccups on any individual input's
capture side. Structural changes build on top of that guarantee.

**Control thread.** All mutating `AudioMixerMatrix` operations (`addOutput`,
`addInput`, `addGroup`, `setGroupInputIds`, `setGroupOutputIds`, `updateInput`,
`removeInput`, etc.) run on the HTTP/CLI thread under one `std::mutex` and call
`rebuildLocked()`. `rebuildLocked()`:

1. Builds the desired set of `(group, output)` buses from the current `groups` and
   `outputs` maps.
2. Removes any `GroupBus` no longer desired and detaches it from its `OutputMixer`.
3. Creates missing `GroupBus` instances and attaches them to the corresponding
   `OutputMixer`.
4. For each bus, ensures each configured input has a running `InputProcessor`,
   adding or removing inputs from the bus as needed.
5. Prunes `InputProcessor` instances that are no longer referenced by any bus.
6. Stops `OutputMixer` instances with no buses and starts ones that have buses.

The audio paths are reconfigured between render callbacks; a running `OutputMixer`
snapshots its bus list under a short lock at the start of each `processRender()`
call, and each `GroupBus` snapshots its source list under a short lock at the start
of each `mix()` call. Shared pointers keep buses alive if they are removed while a
render pass is still using them.

Volume, mute, and HRTF direction changes are atomic and do not require a rebuild:
- `InputProcessor` `setDirection()` stores the requested azimuth/elevation atomically;
  the capture thread applies it before the next processed packet.
- `GroupBus` `setGain()` / `setMuted()` update atomics read directly in `mix()`.
- `OutputMixer` `setMasterVolume()` / `setMasterMuted()` update atomics read directly
  in `processRender()`.

Because structural edits happen at human time scales (a handful of times per
session), the short mutex held during `rebuildLocked()` is not a real-time risk. A
lock-free queue for this frequency would be over-engineering that adds bug surface
for no real benefit.

---

## Public API

`AudioMixerMatrix` (`engine/core/AudioMixerMatrix.hpp`) is the routing matrix. It owns
`InputProcessor` capture/DSP instances (one per input), `GroupBus` mix instances
(one per group+output pair), and `OutputMixer` render instances (one per output).
It exposes the matrix-level identifiers `InputId` and `GroupId`.

```cpp
using InputId  = uint32_t;
using GroupId  = uint32_t;

struct InputConfig {
    std::string name;
    std::string type = "device";  // "device" or "application"
    bool        denoise = false;   // RNNoise (48 kHz only)
    std::string eqPreset;          // "" = off; "voice" = built-in voice EQ
    bool        spatial = false;   // HRTF binaural positioning
    float       azimuth = 0.0f;    // 0 = front, +90 = left, -90 = right
    float       elevation = 0.0f;  // 0 = ear level, +90 = above
    std::string source;            // endpoint name; application: exe name (or a PID)
};

struct GroupConfig {
    std::string name;
    std::string color = "#3b82f6";
    std::vector<InputId>  inputIds;
    std::vector<std::string> outputIds;
    std::map<std::string, float> outputGains; // output name -> send gain, 1.0 = unity
    float       volume = 1.0f;
    bool        muted  = false;
    std::optional<int> knobIndex;
};

struct InputSnapshot {
    InputId id = 0;
    std::string name;
    std::string type;
    std::string source;
    bool denoise = false;
    float volume = 100.0f;  // its own level into every group, 0-200 % (per-app volume)
    bool muted = false;
    std::string eqPreset;
    bool spatial = false;
    float azimuth = 0.0f;
    float elevation = 0.0f;
    float peak = 0.0f;
    float rms = 0.0f;
    float captureMs = 0.0f; // measured: how old captured audio is when it arrives (0 = unknown)
    float periodMs = 0.0f;  // how often packets arrive (about 3 with short periods, else 10)
};

struct GroupSnapshot {
    GroupId id = 0;
    std::string name;
    std::string color;
    std::string cable;
    std::vector<InputId> inputIds;
    std::vector<std::string> outputIds;
    std::map<std::string, float> outputGains; // percent
    float volume = 100.0f;
    bool muted = false;
    std::optional<int> knobIndex;
    float peak = 0.0f;
    float rms = 0.0f;
};

struct OutputSnapshot {
    std::string name;
    std::string device;      // the device it plays on (the automatic output's: "" = none connected)
    float master = 100.0f;  // the Windows volume while windowsVolumeActive
    bool muted = false;      // the Windows mute while windowsVolumeActive
    bool windowsVolume = true;        // setting: follow the device's Windows volume
    bool windowsVolumeActive = false; // following it right now
    uint32_t latencyMs = 0;           // target; 0 = automatic (the lowest that works)
    float bufferMs = 0.0f;            // measured: audio queued at the device
    float sourceMs = 0.0f;            // measured: audio waiting at the sources feeding it
    float driftPpm = 0.0f;            // measured: largest clock correction among them
    float periodMs = 0.0f;            // the device period in use
    bool shortPeriod = false;         // a short one (automatic latency, a device that keeps time)
    uint64_t glitches = 0;            // since it started: the device ran dry (audible gaps)
    uint64_t underruns = 0;           // since it started: a source feeding it ran dry
    float pathMs = 0.0f;              // measured: a source's recording to this device's playback
                                      // (Windows timestamps, slowest source; 0 = unknown)
    SoundTestResult* soundTest;       // the last good sound test, or null (see sound-test)
    std::vector<GroupId> groupIds;
    uint32_t mixingGroups = 0;        // groups it mixes right now: one per groupIds entry
                                      // while open, 0 while offline (fewer = a route that
                                      // shows but plays nothing; a bug)
    float masterPeak = 0.0f;
    float masterRms = 0.0f;
};

struct MixerStateSnapshot {
    bool running = false;
    uint16_t controlPort = 8850;
    std::vector<InputSnapshot>  inputs;
    std::vector<GroupSnapshot>  groups;
    std::vector<OutputSnapshot> outputs;
};

class AudioMixerMatrix {
public:
    // Outputs
    bool addOutput(const std::string& outputHint);
    bool removeOutput(const std::string& outputName);
    std::vector<std::string> outputNames() const;
    float outputMasterVolume(const std::string& outputName) const;
    float outputMasterPeak(const std::string& outputName) const;
    float outputMasterRms(const std::string& outputName) const;
    void  setOutputMasterVolume(const std::string& outputName, float v);
    bool  setOutputMuted(const std::string& outputName, bool muted);
    bool  outputMuted(const std::string& outputName) const;

    // Inputs
    std::optional<InputId> addInput(const InputConfig& cfg);
    bool removeInput(InputId id);
    bool updateInput(InputId id, const InputConfig& cfg);
    bool setInputDirection(InputId id, float azimuth, float elevation);

    // Groups
    std::optional<GroupId> addGroup(const GroupConfig& cfg);
    bool removeGroup(GroupId id);
    bool setGroupName(GroupId id, const std::string& name);
    bool setGroupColor(GroupId id, const std::string& color);
    bool setGroupCable(GroupId id, const std::string& cable);
    bool setGroupVolume(GroupId id, float vol);
    bool setGroupMuted(GroupId id, bool muted);
    bool setGroupOutputGain(GroupId id, const std::string& output, float gainPct);
    bool setGroupKnobIndex(GroupId id, std::optional<int> knobIndex);
    bool setGroupInputIds(GroupId id, std::vector<InputId> ids);
    bool setGroupOutputIds(GroupId id, std::vector<std::string> ids);
    bool addGroupInput(GroupId groupId, InputId inputId);
    bool removeGroupInput(GroupId groupId, InputId inputId);
    bool addGroupOutput(GroupId groupId, const std::string& outputName);
    bool removeGroupOutput(GroupId groupId, const std::string& outputName);

    // Transport / info
    bool start();
    void stop();
    bool running() const;
    MixerStateSnapshot snapshot() const;
    std::vector<EndpointInfo> listEndpoints() const;
    std::vector<ApplicationInfo> listApplications() const;

    // Persistence
    bool save(const std::string& path) const;
    bool load(const std::string& path);
    void setAutosavePath(const std::string& path);
    void setControlPort(uint16_t port);
    bool autosaveEnabled() const;
};
```

`anniaudio-engine mixer`'s interactive text commands (`o <n>`, `+`, `-`, `v <n> <vol>`,
`m <n>`) still address groups and outputs by their **1-based position in the
current listing** for human convenience at a terminal.

---

## Control API surface

Embedded HTTP server inside the `anniaudio-engine mixer` process, bound to
`127.0.0.1:<port>` (default port **8850**, configurable via a `--port`/`-p` CLI
flag or a `controlPort` field in the mixer JSON). A `controlPort` value of `0`
disables the control API entirely. Built on **cpp-httplib** (single-header,
MIT-licensed), vendored under `engine/third_party/httplib/`.

All bodies are JSON. Errors are `{ "error": "human-readable message" }` with a
4xx/5xx status. Mutating routes validate their body before touching the matrix:
a non-object body, a field of the wrong type, an unknown `type`/`eqPreset`, a
volume/send/master outside **0–200 %**, or an `inputIds` entry naming an input
that does not exist is rejected with **400** (unknown ids in the path: **404**),
and nothing is changed.

| Method   | Path                    | Body                                           | Description |
|----------|-------------------------|-------------------------------------------------|-------------|
| `GET`    | `/api/health`           | —                                               | `{ ok, version, pid, uptimeSec, autosavePath, logFile, logSeq, defaultFallback, problems, lastCrash }`. Cheap liveness probe used by the TUI, the test sandbox and the watchdog. `problems`: what went wrong at startup and was worked around, as sentences (a config that could not be read and was replaced, entries skipped; see `docs/CONFIG.md`), plus, while it lasts, one-cable mode unable to keep the cable the Windows default (`failed` or `gave-up`, see `/api/single-cable`); empty normally. `defaultFallback`: what the watchdog does with the Windows defaults while the engine is down, `[{ capture, cable: { id, name }, real: { id, name } }]` (at most one output and one recording step; empty when the defaults need no help). `lastCrash` (0.13.14): the newest crash report of an earlier run, `{ at, what, report }` (Unix time, one sentence, the full path of the report), or `null` |
| `GET`    | `/api/state`            | —                                               | Full snapshot: `{ running, controlPort, inputs, groups, outputs, singleCable, micPath, autoOutput, ... }` (`singleCable`: `{ device, defaultGroup, enabled, keepDefault, keeper, tookBack }`, the keeper's state and count as in `/api/single-cable`). Each input and output carries `status` and `error` (see below) |
| `GET`    | `/api/logs`             | query `since`, `limit`, `level`                 | Entries from the in-memory log ring (last 4000): `{ entries: [{ seq, time, level, component, message }], lastSeq }`. `since` = last seq you have; `level` = minimum `debug`/`info`/`warn`/`error` |
| `GET`    | `/api/logs/stream`      | query `since`                                   | Server-Sent Events: one `data:` JSON log entry per line logged after `since`, plus a heartbeat every 5 s |
| `GET`    | `/api/endpoints`        | —                                               | Live WASAPI endpoints, for the source picker: `{ id, name, isRender, isDefault, isAnniAudio, formFactor, bus, canFollow }` (`formFactor`: Windows' endpoint form factor, 9 = a display; `bus`: the driver's enumerator such as `BTHENUM`, `USB`, `ROOT` for virtual drivers; `canFollow`: the automatic output may play on it) |
| `POST`   | `/api/endpoints/default` | `{ name, capture? }`                           | Make a render endpoint the Windows default output, or with `capture: true` a recording endpoint the default recording device, for every role (console, multimedia, communications). **A system-wide change**: clients call it only when the user asks. Returns `{ name, previous }`; 404 if there is no such device; 403 on a mixer started with `--no-default-changes` (test and sandbox mixers), before the device is looked up |
| `GET`    | `/api/mic-path`         | —                                               | Mic path: the setting (`group`, `output`, `capture`, `restoreDefault`, `enabled`) and how it is working: `capturePresent`, `isDefault` (the cable's recording side is the Windows default recording device), `currentDefault`, `inputs` (names in the mic group), `alsoTo` (other outputs the group feeds), `outputStatus`, `latencyMs`, `bufferMs`, `problems` (sentences, empty when all is well), and the end-to-end check: `signal` (`ok`, `quiet` = nothing sent right now, `missing` = sent but not coming out of the recording side, `unknown` = the recording side cannot be read; empty when off) from `sentPeak` and `receivedPeak` (the last second's peaks going into the cable and coming out of its recording side, linear) |
| `PUT`    | `/api/mic-path`         | `{ group?, output?, capture?, restoreDefault? }` | Change the mic path; omitted fields keep their value. On: `group` must exist, `output` (the cable's playback side) must be a connected output or a mixer output and not the single cable, `capture` (its recording side) a connected recording device. The engine adds the cable as an output if needed, routes the group to it and sets its latency to 30 ms unless it has one. An empty `group` turns it off and leaves the output and route. `restoreDefault` is for clients: the default recording device to switch back to. Returns the same as `GET` |
| `GET`    | `/api/single-cable`     | —                                               | Single-cable mode: the setting (`device`, `defaultGroup`, `restoreDefault`, `keepDefault`, `enabled`) and how it is working: `present` (the cable is connected), `isDefault` (it is the Windows default output), `currentDefault`, `problems` (sentences, empty when all is well), `unassigned` (`{ exe, group, reason }` for apps playing on the cable that are in no group: ignored by the app rules, or their group does not exist) and `keeper` (0.13.8): `{ state, tookBack, lastFrom, error }`, `state` one of `off` (mode or `keepDefault` off), `waiting` (the cable has not been the default yet, or is not connected), `keeping`, `failed` (taking it back failed; tried again every 2 s), `gave-up` (the default moved away again within 30 s of a take-back; only reported until the cable is the default again or the setting changes). A config loaded at startup with the mode and `keepDefault` on counts as agreed: a default that moved while the engine was not running is taken back too (0.13.9), `not-allowed` (`--no-default-changes`); `tookBack` counts the take-backs of this run, `lastFrom` is the default last replaced |
| `PUT`    | `/api/single-cable`     | `{ device?, defaultGroup?, restoreDefault?, keepDefault? }`    | Change single-cable mode; omitted fields keep their value. With a `device`, the engine puts every app actively playing on it, and not yet followed by an application input, into the group its app rule names (`app-rules.json`), else `defaultGroup`, as an application input by exe name; it checks every 2 s. An empty `device` turns the mode off. 400 if the device is not a connected output, is a mixer output, or the default group does not exist. `restoreDefault` is for clients: the Windows default output to switch back to when the mode is turned off (the engine fills it in when it takes the default back and it is empty). `keepDefault` (boolean, default true): once the cable has been the Windows default, a default that moves away is set back to the cable every 2 s pass and logged; a cable that never was the default is left alone, so turning the mode on never changes the default by itself. Returns the same as `GET` |
| `GET`    | `/api/applications`     | —                                               | Running audio sessions (process id, `name`, `displayName`, `windowTitle`, `endpoint`, `isInput`, `isActive`, `isMuted`, `volume`, `isSystem`). One entry per process; the reported endpoint is the session actually playing (active preferred over inactive, render over capture). `windowTitle` is the app's main window title (resolved through same-exe parent processes for windowless audio children), for identification only |
| `GET`    | `/api/events`           | —                                               | Server-Sent Events stream; pushes a `state` event on every change, plus a periodic heartbeat comment |
| `WebSocket` | `/api/ws`            | —                                            | Same live state stream as SSE, delivered as WebSocket text frames (one JSON snapshot per change). Useful for browser/JS clients (their origin must be in `allowedOrigins`) and future UI. Each client is sent to on its own: one that stops reading delays nobody else; after 5 s its connection is closed, and when it connects again it gets the newest state (0.13.11) |

| `POST`   | `/api/inputs`           | `{ name, type, source, denoise?, eqPreset?, spatial?, azimuth?, elevation?, hrtfPath? }` | Add an input source (type = `device` or `application`). An application's `source` is its executable name (`"spotify.exe"`): the input follows the app across restarts and is `offline` while it is not running. A decimal process id is still accepted and captures exactly that process; anything else (a path, a name without `.exe`) is a 400. `denoise` enables RNNoise suppression (48 kHz captures); `eqPreset` = `"voice"` enables the built-in voice EQ. `spatial` enables HRTF binaural positioning at `azimuth`/`elevation` (degrees, -360 to 360; azimuth 0 = front, +90 = left, -90 = right; elevation 0 = ear level, +90 = above) — requires a stereo-or-wider output. `hrtfPath` is a SOFA dataset path; empty means bundled MIT KEMAR. All run engine-side before mixing |
| `POST`   | `/api/inputs/{id}/level` | `{ volume?, muted? }` | An input's own volume (0–200 %) and/or mute (at least one), applied in place without rebuilding routes (safe at fader rates, ramped). Per-app volume for application inputs. Returns the input. `POST /api/inputs` and `PATCH` accept `volume` and `muted` too |
| `POST`   | `/api/applications/volume` | `{ processId, volume?, muted? }` | Windows' own per-app volume (0–100 %) and/or mute of a running app, as the Windows volume mixer sets it: every playback session of the process. For apps that play through a group's cable (they have no input of their own). A system-wide setting of that app that Windows keeps. `404` when the process has no session. Returns the app as in `/api/applications` |
| `PATCH`  | `/api/inputs/{id}`      | `{ name?, type?, source?, denoise?, eqPreset?, spatial?, azimuth?, elevation?, hrtfPath?, volume?, muted? }`| Partial update of an input (omitted fields keep their value); re-creates routes for any groups that use it. Use this to toggle `spatial` on/off or change `hrtfPath`; for smooth live direction changes prefer `POST /api/inputs/{id}/direction` |
| `POST`   | `/api/inputs/{id}/direction` | `{ azimuth?, elevation? }`                 | Live HRTF direction change for a spatialized input. Updates the running spatializer in place without rebuilding its routes — glitch-free and safe at knob-turn rates. No-op on the audio if the input isn't spatial (value is still stored) |
| `DELETE` | `/api/inputs/{id}`      | —                                               | Remove an input and remove it from all groups |
| `POST`   | `/api/groups`           | `{ name, color?, cable?, inputIds?, outputIds?, volume?, muted?, knobIndex? }` | Add a group (mix bus). Set per-output send gains with `PATCH /api/groups/{id}` after creation |
| `PATCH`  | `/api/groups/{id}`      | `{ name?, color?, cable?, inputIds?, outputIds?, outputGains?, volume?, muted?, knobIndex? }` | Partial update of a group. `outputGains` is `{ "<output name>": percent }` — the group's send level towards that output (100 = unity); effective route volume is group volume × send gain. `outputIds` may name offline outputs (unplugged devices stay outputs); an unknown name is a 400 naming it |
| `DELETE` | `/api/groups/{id}`      | —                                               | Remove a group |
| `POST`   | `/api/outputs`          | `{ name }`                                      | Add a render output by endpoint name (a part of the name opens the first device it matches). `409` when that device is already an output |
| `DELETE` | `/api/outputs`          | `{ name }`                                      | Remove an output and disconnect every group from it |
| `POST`   | `/api/outputs/sound-test` | `{ name, input?, level? }` | **Makes a sound.** Plays a short sweep (400 Hz–7 kHz, 120 ms) three times, 0.8 s apart, on the output at `level` % of full scale (default 30; the master volume does not apply, the device's Windows volume does) and records it with `input` (a recording device; default: the Windows default recording device, captured raw, without noise suppression). Blocks for about 4 s, one test at a time. An output with no group is started for the test. Refused with `409` when the output is muted, offline or in error. Returns `{ ok, error?, output, input, afterWindowsMs, queueMs, pathMs, spreadMs, heard, repeats, snr, at }`: `afterWindowsMs` is from the moment Windows plays the sound (the device's play position) to the moment the mic records it (its packet timestamps), so what Windows cannot see: a Bluetooth link, the speaker, the air (about 3 ms per metre) and the mic's own processing; `queueMs` is from the mixer writing it to Windows playing it; `pathMs` is the output's measured path at the time (0 when nothing played). The median of the repeats heard counts; it needs two that agree within 2 ms (`spreadMs`), else `ok` is false with the reason (not heard, too noisy, too much echo). A good result is kept as the output's `soundTest` until the mixer restarts |
| `POST`   | `/api/outputs/auto`     | `{ device }` | The automatic output (`"Automatic output"`, added like any output with `POST /api/outputs`) plays on this connected device now: it moves to the front of the order the output follows. `400` for a device that is not connected, a virtual cable or a hands-free endpoint. Works whether or not the automatic output exists. Returns `{ device, order }` |
| `POST`   | `/api/outputs/master`   | `{ name, volume?, muted?, windowsVolume?, latencyMs? }` | Set an output's master volume, mute, latency and/or whether it follows the device's Windows volume (at least one required). `latencyMs` is how much audio the output keeps queued at the device: `0` = automatic (two device periods, one more after each glitch up to 50 ms; short periods on a device that offers them and keeps time), or 10–200 (never below two device periods; 200 is the whole device buffer, the most robust). Switching between automatic and a set value reopens the device (a short gap). The state reports the measured `bufferMs`, `sourceMs`, `driftPpm`, `periodMs`, `shortPeriod`, `glitches` and `underruns`. While it follows Windows (`windowsVolumeActive`), `volume` and `muted` *are* the Windows volume and mute (0–100 %; higher values are clamped), and Windows' own changes show up in the state. Otherwise they are the engine's own gain (0–200 %). `windowsVolume: false` keeps Windows' level and resets the engine gain to 100 %. Returns `{ name, master, muted, windowsVolume, windowsVolumeActive }` |
| `GET`    | `/api/scenes`           | —                                               | List saved scenes (`%APPDATA%\AnniAudio\scenes\*.json`) |
| `POST`   | `/api/scenes/save`      | `{ name }`                                      | Snapshot current levels (group volumes/mutes/send gains, output masters/mutes) as a named scene |
| `POST`   | `/api/scenes/apply`     | `{ name }`                                      | Apply a scene by matching group/output NAMES; instant level overlay, never a topology change. Returns `{ applied, missing }` |
| `POST`   | `/api/presets/save`     | `{ path? }`                                     | Write current live state to a preset file; empty `path` writes the autosave file. A `path` is relative to the autosave file's folder (`config\mixers\`) and gets `.json` when it has none (0.13.9: it was relative to the engine's working folder, so a bare name landed there; and an empty path was refused). 400 for absolute paths, `..`, more than 200 bytes, control characters and any of `<>:"\|?*` (the last three since 0.13.14). A folder in it that does not exist is created. Saving elsewhere does **not** change where autosave writes. Returns `{ path, saved }` (the full path) |
| `POST`   | `/api/presets/load`     | `{ path }`                                      | Replace the live matrix with a preset file, found as `presets/save` names it (404 if it does not exist). Returns `{ path, loaded }`. The loaded state is then autosaved to the unchanged autosave path; the preset file itself is never modified afterwards. `apiKey`, `bindAddress`, `allowedOrigins` and `controlPort` stay as they are, whatever the preset says (0.13.14) |
| `POST`   | `/api/shutdown`         | —                                               | Graceful stop: answers **202**, then flushes autosave, stops audio and exits 0. **501** when the host process did not register a shutdown handler |

**Input and output status.** `status` says whether audio is actually flowing,
`error` says why not:

| | `status` values |
|---|---|
| input | `active` (capturing), `idle` (not used by any group with an output), `offline` (device not connected, e.g. unplugged headphones or a cable that is not installed; `error` says `'…' is not connected` or `device disconnected`; for an application: not running, `'spotify.exe' is not running`), `error` (the device is there but could not be opened; `error` has the reason). Inputs also carry `pid`: the process an application input is capturing right now (its root process, so child processes such as browser tabs are included), 0 otherwise |
| output | `active` (rendering), `idle` (no group feeds it), `offline` (device not connected), `error` (could not be opened for another reason) |

`offline` is a normal state, not a fault: the device keeps its place and its
settings and is used again as soon as it is back. Engines before 0.5.1 reported
it as `lost`, or as `error` with a `... not found` message.

A device that failed is retried after 5 s, then 10, 20, 40, and at most once a
minute, and immediately when its config changes. Going offline and coming back
are logged once at info level; the retries in between only at debug level.
Structural group changes (connect/disconnect an output, add/remove an input,
rename, cable, mute) are logged at info level by component `mixer`.

**Logging.** `anniaudio-engine mixer` writes `%LOCALAPPDATA%\AnniAudio\logs\mixer.log` (rotated at 5 MB, 3 kept;
`--log-file`, `--log-level debug|info|warn|error`). Every 4xx/5xx response and
every mutation (at debug level) is logged with component `http`.

**State model: inputs → groups → outputs.**
- An *input* is a source (`device` = WASAPI endpoint, `application` = an app captured via process loopback, by executable name).
- `GET /api/state` also carries `singleCable: { device, defaultGroup, enabled }`,
  `micPath: { group, output, capture, enabled }` and
  `autoOutput: { name, device, order }` (the automatic output: its reserved name,
  the device it plays on now, `""` if none, and its order, newest first).
- A *group* is a mix bus: one fader/mute, a color, (no `cable` since 0.13.3: a non-empty `cable` in a request is a 400; a group plays into a cable by naming it in `outputIds`), a list of input IDs, and a list of output names it feeds.
- An *output* is a render endpoint with a master fader. `Automatic output` is
  the output that follows the newest connected headphones or speakers (see
  `docs/CONFIG.md`).

**Optional `knobIndex` field.** Each group may carry an optional `knobIndex: 0..5 | null` in its config/state, settable from the TUI or any API client. This gives the Loupedeck plugin (or any future physical controller) a stable mapping from a physical control to a specific group that survives groups being reordered, added, or removed.

**SSE, not polling.** `/api/events` is the source of truth for "did anything change" for both the TUI and the Loupedeck plugin. Every structural or volume/mute change broadcasts a `state` event to all connected listeners. Each event is the whole state, so a client that reads slowly gets the newest one and not those it missed (0.13.10). An open stream holds a server thread; the pool grows from 16 to 128, so close streams you no longer read.

**COM/WASAPI threading note.** HTTP worker threads that touch `IMMDeviceEnumerator`/`IMMDevice` (e.g. `/api/endpoints`, or preparing a new input for `POST /api/inputs`) must call `CoInitializeEx(nullptr, COINIT_MULTITHREADED)` once per thread before doing so, matching the apartment model already used by `InputProcessor` and `OutputMixer` audio threads. cpp-httplib's worker threads are plain OS threads with no COM initialization by default.

---

## TUI

`src/anniaudio` is a Textual app (`anniaudio.bat`) with a Mixer tab and
developer tabs (Logs, Tests, Process, Events, API console). It uses
`anniaudio.client.MixerClient` (async httpx; `/api/events` and
`/api/logs/stream` with automatic reconnect). See `docs/TUI.md`.

---

## Loupedeck Live plugin

`integrations/loupedeck/` is a C# Logi Actions SDK plugin and a pure HTTP client of
the control API. It is built with:

```powershell
dotnet build integrations/loupedeck/src/AnniAudioMixerPlugin.csproj -c Release
```

Actions mirror live mixer state and update automatically when groups/outputs/scenes
are renamed, added, or removed. The post-build step links the plugin into the Logi
Plugin Service and hot-reloads it. See `integrations/loupedeck/README.md` for details.

---

## Migration notes

- Removed: the `"midi"` block in `config/mixers/*.json` and its handling in
  `cmdMixer`. Mixer JSON files are now pure presets. The current shape is
  `inputs`, `groups`, and `outputs`. Legacy shapes (`output` + `strips`, or
  `outputs` + `routes`) may still be accepted and converted automatically on load.
- Kept: `anniaudio-engine midi list` / `anniaudio-engine midi <device-hint>` as a standalone
  diagnostic with no relationship to the mixer.
- `anniaudio-engine mixer` drives `AudioMixerMatrix`, which owns `InputProcessor`
  (one per input), `GroupBus` (one per group+output pair), and `OutputMixer` (one
  per output). The interactive text commands resolve position → group/output at the
  point of use.

## Test hooks

Off unless the mixer runs with `--test-hooks` (the API tests' sandboxes do;
`SandboxMixer(test_hooks=True)`); `404` otherwise. They inject faults and are
not part of the API's promise.

| Method | Path | Body | Description |
|---|---|---|---|
| `POST` | `/api/test/device-lost` | `{ output }` | The playing output acts as if its device had disappeared (as on an unplug or a driver reset); the next maintenance pass handles it like the real thing. On an open output that is not playing (no group routed), its next start fails as on a device gone before it started (0.13.9). `409` when there is no such open output |
| `POST` | `/api/test/device-open` | `{ fail?, delayMs? }` | The next `fail` device opens of the maintenance pass fail (reason `failed by a test hook`; shown as status `error`), and each of its opens first waits `delayMs`, as a slow driver does, until set back to 0. Whole numbers 0 to 60000, else `400` |
| `POST` | `/api/test/crash-during-save` | — | The next save of the config writes half its temporary file, then the engine ends (exit code `0xDEAD`), as a crash in the middle of a save would |
| `POST` | `/api/test/crash` | `{ how }` | The engine crashes for real: `access` (reads a forbidden address), `throw` (an exception nobody catches), `abort`, `abort-twice` (on two threads) or `overflow` (endless recursion) |
| `POST` | `/api/test/device` | `{ name, connected?, ppm?, level? }` | Only with `--test-devices`: plugs a test device in or out, or lets its clock run fast or slow |
| `GET` | `/api/test/recording` | `?name=&frames=` | Only with `--test-devices`: the last `frames` a test output played, as raw 32-bit floats |
