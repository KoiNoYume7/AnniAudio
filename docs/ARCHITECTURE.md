<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio — Architecture

This document describes the parts of AnniAudio that exist and run today. For the
long-term design that is not yet implemented, see `docs/DESIGN-FUTURE.md`.

---

## Design Principles

**One process.** Everything runs in a single background service (`anniaudio-engine mixer`). No inter-process complexity for the core audio chain.

**Driver-first (eventually).** The goal is to own a virtual WDM device so apps see it as real hardware. The driver in `driver/` builds but is not yet Microsoft-signed, so it cannot load on a normal Windows install. Until then, the mixer captures applications per process (WASAPI process loopback) and devices directly. In one-cable mode every app plays into one existing virtual cable, the Windows default, and the mixer captures each app on it by process loopback (the per-group cables were removed in 0.13.3).

**Non-destructive.** If AnniAudio crashes or is killed, Windows audio falls back gracefully. We never break the system.

**API-first.** Every feature exposed by the TUI or plugin is also exposed by the local REST+SSE control API. The UI is just a client.

**Config as source of truth.** All mixer state lives in `%APPDATA%\AnniAudio\mixers\main.json` (autosaved while running) and supporting files under `config/`. Restart the mixer and it restores exactly.

---

## Source Layout

| Directory | What it is | Status |
|---|---|---|
| `engine/app/` | `anniaudio-engine.exe`: command entry points (`list`, `default`, `mixer`, `watch`) and data locations (`AppPaths`) | Active |
| `engine/core/` | `audio_core` static library: `AudioMixerMatrix`, `InputProcessor`, `GroupBus`, `OutputMixer`, `audio_utils`, `global_hotkeys`, `log` | Active |
| `engine/server/` | `audio_server` static library: `MixerControlServer` (REST + SSE + WebSocket), one `*Routes.cpp` per resource, `ApiAccess` (who may use it), `HttpServer` (httplib's server, able to end open connections), `ApiJson` helpers | Active |
| `engine/dsp/` | `audio_dsp` static library: `EqChain`, `NoiseSuppressor`, `Spatializer` | Active |
| `engine/cli/` | `anniaudioctl`, the standalone command-line client of the control API | Active |
| `src/anniaudio/` | Python package: Textual TUI (mixer + developer tabs), async API client, sandbox mixer, checks | Active |
| `tests/` | pytest suites: control API against a sandbox mixer, TUI, project invariants | Active |
| `integrations/loupedeck/` | Loupedeck / Logi Actions C# plugin that talks to the control API | Active |
| `driver/` | WDM PortCls virtual audio driver source and `.inf` template (MS-PL); `driver/tools/` holds the build/sign/install scripts and the `anniaudio.ps1` control panel | Built but unsigned |
| `engine/tests/unit/` | C++ unit tests (`anniaudio-unit-tests`), built by default | Active |
| `engine/tests/dsp/` | Tests of `engine/dsp/` on known signals (`anniaudio-dsp-tests`), built by default | Active |
| `engine/tests/poc_hrtf.cpp` | Renders a file to listen to the 3D audio | Not built by default; see `docs/BUILDING.md` |
| `config/` | Example mixer configs, app-rules template, presets, cables. Your own config lives in `%APPDATA%\AnniAudio` (see `docs/CONFIG.md`) | Examples |

---

## Layer 0 — Virtual WDM Driver

**What it does:** Creates virtual audio devices that appear in Windows as real hardware. Apps route audio to them as they would any speaker or microphone.

**Technology:** Windows Driver Model (WDM) / PortCls. Written in C, compiled with the Windows Driver Kit (WDK).

**Starting point:** Microsoft's `sysvad` sample driver — a fully functional virtual audio device available at https://github.com/microsoft/Windows-driver-samples/tree/main/audio/sysvad. We build on top of it rather than from scratch. License is MIT.

**What we expose:** N configurable virtual audio devices, each with a render and a capture endpoint. The number and names are controlled by `config/cables.json` and emitted into `AnniAudioCable.inf` by `driver/tools/generate-inf.ps1`.

**Current status:** The driver builds and can be installed in test-signing mode. It is not Microsoft-signed, so the daily mixer path does not use it.

**Key challenges:**
- Kernel-mode code — bugs cause BSODs, not crashes. Be careful.
- Requires code signing. For development, use test signing mode. For distribution, an EV certificate or Microsoft attestation signing is required.
- Driver must be packaged as a `.inf` + `.sys` + `.cat` bundle with an installer that handles elevation.

---

## Layer 1 — WASAPI Audio Engine

**What it does:** Captures audio from physical devices, render-loopback endpoints, or per-process loopback, runs it through capture-side DSP, and renders the result to a real output device.

**Technology:** Windows Audio Session API (WASAPI), running in shared mode.

**Key concepts:**
- Capture side: a physical microphone, a render endpoint via `AUDCLNT_STREAMFLAGS_LOOPBACK`, or a specific process via `ActivateAudioInterfaceAsync` with `PROCESS_LOOPBACK_MODE`.
- Render side: after processing, we push audio to the selected render endpoint via a WASAPI render client.
- Each input is captured and processed by one `InputProcessor` instance (`engine/core/InputProcessor.cpp`).
- Each (group, output) pair is mixed by one `GroupBus` instance (`engine/core/GroupBus.cpp`).
- Each output is rendered by one `OutputMixer` instance (`engine/core/OutputMixer.cpp`).

**Format handling:** WASAPI devices expose a mix format (typically 48 kHz / 32-bit float). `InputProcessor` opens capture clients in the device's preferred format and resamples to a fixed 48 kHz processing rate. `OutputMixer` renders at 48 kHz float and uses `AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM` so WASAPI converts to the endpoint's native format. No external resampler library is used.

---

## Layer 2 — Routing Matrix

**Implementation:** `AudioMixerMatrix` (`engine/core/AudioMixerMatrix.cpp`) orchestrates `InputProcessor`, `GroupBus`, and `OutputMixer` instances.

Audio flows one way: **inputs → groups → outputs**.

- An **input** is a single capture source (device or application). It gets a stable `InputId` and carries capture-side DSP flags.
- A **group** is a mix bus (virtual cable). It has one fader/mute, a colour, a list of `inputIds`, and a list of `outputIds`.
- An **output** is a render endpoint with a master fader/mute.

For each input in a group, `AudioMixerMatrix` ensures one `InputProcessor` is running and adds it to every `GroupBus` for that group. For each output in a group's `outputIds`, it creates a `GroupBus` and attaches it to the corresponding `OutputMixer`. Sending a group with one input to two outputs therefore mixes the input once and feeds two separate group buses; the capture-side DSP runs only once per input.

**Cost.** Capture-side DSP described in Layer 3 — RNNoise, EQ, and the two-FFT HRTF spatializer — is now instantiated and run once per input, not once per `(input, output)` route. A microphone with noise suppression, voice EQ, and HRTF enabled that is sent to three outputs runs one RNNoise instance, one EQ chain, and two HRTF convolutions total. CPU cost now scales with `inputs` for routed audio, regardless of how many outputs a group feeds.

**Consistency.** `InputProcessor` writes the processed 48 kHz stereo signal to a `MultiReaderRingBuffer`. Every `GroupBus` that consumes that input reads from the same ring with its own cursor, so all outputs hear the same cleaned/EQ'd/spatialized signal.

The effective volume of a group into an output is `group.volume × outputGains[output]`. The `OutputMixer` then applies its own `master` volume/mute and a per-buffer brickwall limiter (default -0.1 dBFS). All level changes use atomics and do not glitch audio.

---

## Layer 3 — DSP Chain

DSP is **per input**. `InputProcessor` runs the capture-side DSP once and writes the processed 48 kHz stereo signal to a ring buffer. Every `GroupBus` that consumes that input reads from the same ring with its own cursor, so a noise-suppressed, EQ'd, or spatialized input routed to multiple outputs still sounds the same through every output it feeds.

For each input, `InputProcessor::Impl::init()` allocates:
- `NoiseSuppressor` (RNNoise) if `denoise == true` and capture rate is 48 kHz
- `EqChain` if `eqPreset == "voice"`
- Two `dsp::Spatializer` instances plus a colour-compensation EQ if `spatial == true`

The runtime order in `InputProcessor::Impl::processPacket()` is:

```
captured frame (source rate)
    -> RNNoise denoise (source rate)
    -> EQ (source rate)
    -> split to front-left / front-right
    -> [if spatial] resample to 48 kHz,
        convolve each channel as its own virtual speaker, sum,
        apply colour-compensation EQ
    -> [otherwise] resample/convert to 48 kHz stereo
    -> write to MultiReaderRingBuffer

GroupBus mix (per output, driven by OutputMixer render callback):
    -> read each input's ring buffer
    -> sum and apply group volume/mute
    -> channel convert if needed (e.g. mono output)

OutputMixer render loop (per output):
    -> call each GroupBus into a scratch buffer
    -> sum into mix buffer
    -> apply output master volume/mute
    -> clamp and write to render device
```

**Spatializer stereo preservation:** A spatialized source keeps its left/right channels and convolves each as its own virtual speaker (left at `azimuth+spread`, right at `azimuth-spread`). The two binaural results are summed, preserving the stereo image and externalizing it instead of collapsing to a mono point. Live direction changes are applied between blocks; they are glitch-free and safe at knob-turn rates.

### DSP Node: Parametric EQ

Implemented as a series of biquad IIR filters in series (`engine/dsp/eq.cpp`).

Filter types: peaking EQ, low shelf, high shelf, low-pass, high-pass, notch, allpass.

Each band stores: frequency (Hz), gain (dB), Q factor, type.

Reference: Audio EQ Cookbook by Robert Bristow-Johnson — https://webaudio.github.io/Audio-EQ-Cookbook/audio-eq-cookbook.html

Coefficients are computed in double precision even when audio buffers are float, to avoid precision loss at low frequencies.

### DSP Node: Noise Suppression

**RNNoise** — open source, BSD licensed: https://github.com/xiph/rnnoise
- CPU-based recurrent neural network.
- Fixed 480-sample frames (10 ms at 48 kHz), mono only.
- ~1–2 % CPU on modern hardware.
- Works best for speech; less effective for music.

RNNoise is the only noise-cancellation backend in the current code. It is skipped for sources that are not 48 kHz.

### DSP Node: Spatial Audio (HRTF)

`engine/dsp/spatializer.cpp` performs FFT-based overlap-add convolution, once per ear per channel.

**HRTF dataset bundled:**
- MIT KEMAR — default, no restrictions: http://sound.media.mit.edu/resources/KEMAR.html

SOFA files can be loaded via `libmysofa`. A file is read once and shared by all inputs (0.13.14).

**Libraries:**
- `libmysofa` — reads SOFA format HRTF files, BSD-3-Clause license: https://github.com/hoene/libmysofa
- `KissFFT` — FFT implementation, BSD license: https://github.com/mborgerding/kissfft

---

## Layer 4 — API Server

**Technology:** `cpp-httplib` — header-only HTTP server, MIT licensed: https://github.com/yhirose/cpp-httplib

**Current implementation:** The mixer process (`anniaudio-engine mixer`) embeds an HTTP + SSE + WebSocket server on the configured `controlPort` (default **8850**, set by the `--port` CLI flag or a `controlPort` field in the mixer JSON). It listens on `127.0.0.1` by default: programs on this PC need no key, web pages only get in from `allowedOrigins`, and the network only with a `bindAddress` and an `apiKey` (`docs/MIXER-CONTROL-API.md`, "Who may use it"). The full endpoint list is in `docs/MIXER-CONTROL-API.md`.

The server runs a thread pool for HTTP handlers and a dedicated broadcast thread for SSE. Every state change broadcasts a full `state` event to connected clients.

---

## Layer 5 — Config System

**Files:**
- `%APPDATA%\AnniAudio\mixers\main.json` — live autosaved mixer state (`running`, `controlPort`, `inputs`, `groups`, `outputs`).
- `%APPDATA%\AnniAudio\scenes\*.json` — named level overlays (group volumes/mutes/send gains, output masters/mutes).
- `config/app-rules.json` — semi-automatic app assignment rules for the TUI.
- `config/presets/*.json` — biquad EQ band lists.
- `%APPDATA%\AnniAudio\hotkeys.json` — optional global hotkey bindings loaded by `anniaudio-engine mixer`.
- `config/cables.json` — virtual cable list used by `driver/tools/generate-inf.ps1`.

**Technology:** nlohmann/json — header-only, MIT licensed: https://github.com/nlohmann/json

**Behavior:** `AudioMixerMatrix::load()` reads a mixer preset, `save()` writes it, and `maybeAutosave()` writes `m_autosavePath` after every mutating API call. Every file is written through `writeFileSafely()` (`engine/core/safe_file.cpp`): a temporary file, forced onto the disk, then renamed over the old one.

---

## Threading Model

| Thread | Responsibility |
|---|---|
| Main thread | Parses options, loads the config (`AudioMixerMatrix::load`), starts the control server, waits for the stop signal, then flushes the autosave |
| Capture thread (one per `InputProcessor`) | WASAPI capture, per-input DSP, writes to `MultiReaderRingBuffer` |
| Render thread (one per `OutputMixer`) | Calls `GroupBus::mix()`, sums group signals, applies master volume/mute, writes to the render device; notices a lost device |
| Maintenance thread (`maintenanceLoop`, every 2 s) | `maintainDevices()`: single-cable app assignment, lost and returning devices, the automatic output, the mic path check, the watchdog's fallback plan |
| Autosave thread (`autosaveLoop`) | Writes the config 250 ms after the last change; retries every 2 s while the file cannot be written |
| HTTP worker pool | cpp-httplib request handlers; they call into `AudioMixerMatrix` |
| Broadcast thread | Puts the newest state in each SSE and WebSocket client's mailbox: at once after a change, and every 200 ms when levels moved; it never sends itself, so it never waits for a client. With no client it builds no state |
| Sender thread (one per WebSocket client) | `wsSendLoop`: sends that client its newest state; ends the connection when the client has not read for 5 s (0.13.11) |

Each audio thread calls `AvSetMmThreadCharacteristics(L"Pro Audio", ...)`. The DSP hot path is allocation-free: all DSP state, ring buffers, and mix buffers are allocated before the thread starts.

### Who owns what, and which lock guards it

The rules the engine keeps (reviewed in 0.13.4). A change that breaks one of
them needs a reason written next to it.

- **`AudioMixerMatrix::Impl::mtx`** (recursive) guards everything the matrix
  holds: inputs, groups, outputs, pending outputs, group buses, per-output
  settings, single-cable and mic path settings, the automatic output's order.
  Every public method takes it; `*Locked` methods expect it held. It is
  recursive because single-cable assignment calls public methods while
  holding it.
- **Slow work never holds `mtx` when it can be avoided.** Opening a device can
  take seconds (a Bluetooth headset still connecting); listing endpoints and
  audio sessions asks Windows. While `mtx` is held, the control API and the
  state stream wait. So:
  - `maintainDevices()` works in three steps: under `mtx` it notices lost
    devices and decides what to open; without it, it lists endpoints and
    processes and opens the devices; under `mtx` again it takes each result
    only if it still fits (the output was not removed or added meanwhile, the
    input's config did not change) and rebuilds the routes once.
  - One-cable mode's keeper (`keepCableDefault`, end of each pass) decides
    under `mtx` and makes the cable the Windows default without it, then
    takes the result under `mtx` only if the cable is still the same.
  - The API's lists (`listEndpoints`, `listApplications`,
    `setApplicationLevel`, `setAutoOutputDevice`'s endpoint list) use their own
    enumerator without `mtx`.
  - Still under `mtx`, on purpose: a device a request asks for (adding an input
    to a group opens it; changing an output's latency reopens it; the mic path
    adds its cable), loading the config at startup, and reopening an output
    whose short periods failed. These are answers to an explicit action.
- **Routes belong to the matrix; the output mixes what it is given.**
  `rebuildLocked()` makes the `groupBuses` map match the config: one bus per
  (group, open output). A bus counts only if its output is actually mixing it
  (`OutputMixer::hasGroupBus`): an output object that was replaced (its device
  back after a loss, the automatic output moved) starts with none and gets
  fresh buses. The state reports `mixingGroups` per output; the tests check it
  equals the groups routed there.
- **An input processor is destroyed only after every bus let go of it**
  (`destroyProcessorLocked`), so a render thread never mixes a freed source.
  That goes for a dropped bus too: the render thread may hold it for one more mix,
  so `rebuildLocked` takes its inputs away first (0.13.15.1).
- **An output whose device could not be opened again** (`reopenLocked`) becomes a
  pending one in the next `rebuildLocked`, and is retried like one that failed at
  the start (0.13.15.1).
- **`OutputMixer` and `GroupBus`** guard their own lists with short private
  locks the render thread takes once per pass; they never call back into the
  matrix.
- **Autosave**: mutators only mark the config dirty (`saveMtx`, never while
  waiting on anything); the autosave thread takes a snapshot under `mtx` and
  writes the file without it.
- **Starting**: the engine takes its API port before it loads the config,
  so a second engine (a second autostart, a double click) stops there with
  exit code 3 and never opens a device. The port is taken without
  `SO_REUSEADDR`: with it Windows let a second engine share the port, and both
  played. The API answers once the config is loaded.
- **Stopping**: the maintenance thread stops first (it changes the config
  too), then the autosave thread writes what is pending, then the devices
  close. A change that could not be saved is logged as an error.
- **Stopping the server** (`MixerControlServer::stop`): it ends the open streams
  itself, gives other requests one second, then cuts what is left. httplib would
  wait for a program that no longer reads (0.13.11).
- **Lock order**: `passMtx` (one maintenance pass at a time, the
  single-cable scan included) → `mtx` → `saveMtx` / an object's own lock. Never
  the other way round.

---

## Dependency Table

| Library | Purpose | License |
|---|---|---|
| Windows SDK / WASAPI | Audio capture and render | Windows SDK |
| WDK / PortCls | Kernel audio driver | Microsoft |
| RNNoise | CPU noise suppression | BSD |
| libmysofa | HRTF SOFA file loading | MIT |
| KissFFT | FFT for HRTF convolution | BSD |
| cpp-httplib | HTTP + SSE API server | MIT |
| nlohmann/json | JSON config | MIT |

---

## Known Issues and Open Questions

- **Driver signing for distribution:** EV cert or Microsoft attestation signing required. For personal use, test signing mode is sufficient. Microsoft attestation signing is the target for open source distribution.
- **HRTF licensing:** MIT KEMAR (no restrictions) is bundled. SADIE II (free) and user-provided SOFA files are supported. IRCAM Listen requires attribution and is not bundled. See `docs/history/RESEARCH.md` for historical notes.
- **Exclusive mode conflicts:** If another app grabs a device in exclusive mode, WASAPI capture from it will fail. The mixer surfaces this as a failure to add the input.
- **FFTW GPL:** Not used. KissFFT only; pffft is a future fallback if performance is insufficient.
- **Windows version target:** Win11 only.
