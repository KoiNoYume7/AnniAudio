<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio — Roadmap

Phases are defined by completion criteria, not dates. Work on phases can overlap where dependencies allow. Phase 0 is the most important — skipping it causes pain later.

---

## Phase 0 — Research and Foundations

**Goal:** Every major component has a working proof of concept. No unknowns going into Phase 1.

- [x] Finalize the config JSON schema — done, see `docs/CONFIG.md`
- [x] Finalize the mixer REST API schema — done, see `docs/MIXER-CONTROL-API.md`
- [x] Decide Windows version target — **Win11 only**
- [x] Decide UI stack — **Textual TUI + Loupedeck C# plugin; graphical UI later (stack not chosen yet)**
- [x] Read through Microsoft `sysvad` sample driver and understand the structure
- [x] Write a minimal WDM virtual audio device that appears in Windows (driver builds; not signed)
- [x] Get WASAPI loopback capture working — capture what's playing on a device
- [x] Integrate RNNoise in a test harness — confirm it reduces noise on a test signal
- [x] Load a SOFA HRTF file with libmysofa, apply convolution to a test signal, verify it sounds spatial through headphones — `poc_hrtf` (Phase 3 Stage A)
- [x] Implement a basic biquad parametric EQ and verify it shapes frequency response correctly

**Exit criteria:** Every component listed above works in isolation. No major technical unknowns remain.

---

## Phase 1 — Virtual Driver and Basic Routing

**Target:** Windows 11 only.

**Goal:** AnniAudio appears as an audio device in Windows and audio flows through it end-to-end.

- [x] Virtual WDM driver built from sysvad, stripped to essentials
- [x] WASAPI engine — capture from virtual device or loopback, render to real output
- [x] In-memory routing matrix
- [x] Config file loading and saving
- [ ] Driver installer + attestation signing so the driver loads without test signing
- [ ] Verify: set AnniAudio as output device in any app, hear audio through speakers

**Exit criteria:** You can select AnniAudio Cable 1 as your output device in Windows and audio comes out your headphones (requires signed driver).

---

## Phase 2 — DSP Chain + Routing Matrix

**Goal:** Audio flowing through AnniAudio can be processed and routed to multiple outputs.

- [x] `InputProcessor`/`GroupBus`/`OutputMixer` pipeline — per-input capture/DSP, shared group buses, per-output render
- [x] `AudioMixerMatrix` orchestrating multiple outputs with per-group send gains
- [x] Parametric EQ node (`EqChain`) — all filter types
- [x] Noise suppression node (`NoiseSuppressor`) using RNNoise
- [x] Per-input/per-group volume/mute, per-output master/mute
- [x] Send gains and scenes (level snapshots)
- [x] Audio thread at `THREAD_PRIORITY_TIME_CRITICAL`
- [x] Output safety limiter (hard dB ceiling)

**Exit criteria:** Mic input through AnniAudio has audible noise removed. EQ visibly shapes the frequency response. CPU usage is reasonable.

---

## Phase 3 — Spatial Audio

**Goal:** HRTF-based spatial audio works, sounds noticeably good through headphones,
and is a first-class node in the live mixer (not just a standalone POC).

Built once as a reusable `Spatializer` DSP class (`engine/dsp/spatializer.{hpp,cpp}`),
then wired into the pipeline in two phases: per-input positioning first (daily value),
per-output virtualization second (the Windows Sonic replacement). The engine — FFT
overlap-add convolution on KissFFT, HRIRs from libmysofa — is shared by both.

Dependencies vendored in `engine/third_party/`: **KissFFT** (BSD, FFT), **libmysofa** 1.3.5
(SOFA reader), **miniz** (zlib-compatible inflate for libmysofa's gzip'd HDF5 chunks,
avoids a full zlib build). Default dataset: **MIT KEMAR** at `assets/hrtf/mit_kemar.sofa`.

### Stage A — POC + convolution engine — **DONE**
- [x] Vendor KissFFT + libmysofa (+ miniz) and bundle MIT KEMAR
- [x] `Spatializer` DSP class: `loadHrtf()` (libmysofa resamples to the stream rate),
      `setDirection(az, el)`, real-time-safe `process()` (mono in → interleaved stereo).
      Overlap-add with a fixed tail, so any block size ≤ maxBlock convolves correctly —
      drops straight into the mixer's variable frame counts.
- [x] ITD preserved by placing each ear's HRIR at its libmysofa onset delay.
- [x] `poc_hrtf` verification harness (`build/bin/Release/poc_hrtf.exe`):
      - block-size invariance (Δ ≈ 6e-7), impulse response == dataset HRIR (Δ ≈ 3e-8)
      - physical spatial cues: ILD symmetric to ±11.8 dB, ITD to ±667 µs (the human max)
      - renders `hrtf_orbit_48k.wav`, a binaural orbit for the human "does it sound 3D?" gate.

### Stage B — Per-input positioning (mixer integration) — **DONE**
- [x] `spatial` + `azimuth`/`elevation` on the **input** config model
      (mirrors `denoise` / `eqPreset`), through matrix → control server → JSON persistence.
- [x] A spatialized input keeps its left/right channels and virtualizes them:
      each channel is convolved as its own virtual speaker (left at azimuth+30°,
      right at azimuth-30°) and the two binaural results are summed — this preserves
      the stereo image and externalizes it instead of collapsing to a mono point.
      The engine change lives in `InputProcessor` (two `Spatializer` instances per
      input). All state is pre-allocated before the capture thread starts; the
      binaural pair is written as stereo interleaved frames. (A future mono
      point-source mode can place a single source at an exact azimuth for
      callouts/voices.)
- [x] Live, glitch-free direction changes: `InputProcessor::setDirection()` queues an
      atomic request applied on the capture thread between blocks (no HRIR-swap race);
      the overlap tail is kept so a moving source cross-fades instead of clicking.
      `POST /api/inputs/{id}/direction` is the live path; `PATCH` toggles spatial on/off.

### Stage C — Surface + document
- [x] TUI: `H` toggles spatial, `Y` aims it, `3D±az` tag on the source row.
- [x] `docs/MIXER-CONTROL-API.md` documents the fields + the direction endpoint.
- [x] Loupedeck: an azimuth dial action (a physical knob is the natural fit).
- [x] HRTF dataset selection per input (empty path falls back to bundled MIT KEMAR).
- [ ] Optional daily-phase polish: reverb for externalization.
- [x] Flip README Phase 3 to "in daily use" once it's had real mileage.

### Stage D — Per-output virtualization (Windows Sonic replacement)
- [ ] Flag an output as spatial; map a virtual 5.1/7.1 layout to fixed directions and
      binauralize the mix — reuses the same `Spatializer`, near-free once Stage B ships.
- [ ] Bundle SADIE II as the high-quality dataset option; support user-provided SOFA paths.

**Exit criteria:** A mono source positioned via a per-input direction sounds clearly 3D
through headphones and tracks its position live from the TUI/Loupedeck. Noticeably
better than Windows Sonic.

---

## Phase 4 — API, Hotkeys, and CLI

**Goal:** Everything is controllable programmatically, without touching a config file or UI.

- [x] HTTP REST + SSE control API via cpp-httplib (`anniaudio-engine mixer`)
- [x] Mixer core operations exposed as endpoints (see `docs/MIXER-CONTROL-API.md`)
- [x] WebSocket event stream (`/api/ws`) as an alternative to SSE
- [x] API key auth, loopback-only by default, LAN as explicit opt-in
- [x] Global hotkeys via Win32 `RegisterHotKey`
- [x] All hotkey bindings configurable in `%APPDATA%\AnniAudio\hotkeys.json`
- [x] Standalone CLI client (`anniaudioctl`) wrapping the API
- [x] CLI: list devices, get/set routes, load preset, toggle features, adjust gain

**Exit criteria:** Every feature can be triggered from a PowerShell one-liner via a dedicated CLI.

---

## Phase 5 — UI

**Stack: WinUI 3 with C# on .NET 10** (chosen in 0.12.0, see [decision 0003](decisions/0003-gui-technology.md); the early Electron stub was removed in 0.3.0). It talks to the same REST API and WebSocket as every other client — no special IPC needed. See [GUI.md](GUI.md).

**Goal:** A control panel that's actually good to use.

- [ ] Routing matrix view with visual drag-and-drop wiring
- [ ] Per-cable mixer — gain sliders, mute buttons, live level meters
- [ ] EQ editor — visual frequency response curve, draggable bands
- [ ] Noise cancellation toggle and threshold slider
- [ ] Spatial audio toggle and HRTF profile selector
- [ ] Preset manager — save, load, rename, delete
- [ ] Hotkey configuration panel
- [ ] System tray icon — quick mute, preset switch, open UI
- [ ] Settings page — API port, startup behavior, device defaults

**UX philosophy:** Phase 5 is about building a product for *everyone*, not just enthusiasts. The default experience should be as simple as the Windows 11 Sound settings (pick an output, mute what you don't want, done), with an optional **Advanced** mode that exposes the full routing matrix, per-app sends, DSP chain, and API. The GUI reaches full mixer parity with the TUI before 1.0 (0.14); after that the TUI is the developer tool and the Loupedeck plugin a control surface.

**Exit criteria:** The UI exposes every feature and is genuinely pleasant to use.

---

## Phase 6 — Installer and Packaging

**Goal:** One installer. One reboot. Done.

- [ ] Installer technology not chosen (NSIS, WiX, and Inno Setup are candidates; nothing exists)
- [ ] Driver signing: test signing instructions for personal use, Microsoft attestation signing for open source distribution
- [ ] AnniAudio registered as a Windows service — starts with Windows, runs in background
- [ ] Graceful startup and shutdown handling
- [ ] Uninstaller removes driver cleanly and leaves no trace
- [ ] GitHub Actions CI — builds on push, runs tests
- [ ] GitHub releases with installer artifacts attached
- [ ] Auto-updater — check for new releases and install them with minimal user friction

**Exit criteria:** Download installer, run it, reboot. AnniAudio is running. Uninstall leaves the system exactly as it was.

---

## Single-cable mode (0.7.0, 0.8.0)

**Goal:** clean per-app mixing with **one** virtual output instead of one cable per group.

Process loopback captures an application's audio whatever device it plays on. So
when the Windows default output is a single silent virtual device, every app plays
into it unheard, the mixer captures each app separately, and each app is heard only
through its group. No per-app routing and no app restarts are needed.

- [x] Application inputs that follow an executable name, not a process ID (re-attach when the app restarts) — 0.7.0
- [x] Automatic assignment of new apps to a default group (otherwise an unassigned app is silent) — 0.8.0, in the engine
- [x] Detect the single virtual output and guide the user through making it the default — 0.8.0 (TUI `O`)
- [x] A mic path for other apps: the processed mic into a second cable line, whose recording side apps select; low-latency outputs (30 ms instead of 200) — 0.9.0 (TUI `P`, `L`)
- [ ] Graphical setup in the future GUI
- [x] Drift compensation (resampling) instead of skipping ahead, for long-running low-latency paths — 0.10.0
- Known limits: apps set to a fixed device (not "Default") bypass it; exclusive-mode streams cannot be captured

**Which virtual device:** our own driver (`driver/`, Phase 1), attestation-signed so it
installs without test mode. A single silent output is the simplest form of that driver.
This is deliberately **later** (v2.0 territory). Until then AnniAudio detects
third-party cables (VB-Cable, VAC) and recommends one, but never bundles them (see
[Road to 1.0](#road-to-10)). The mode itself works with any silent output, so it
is developed and tested now with an installed virtual cable (Muzychenko VAC), or any
enabled output nobody listens to (e.g. a TV muted with its own remote).

---

## Road to 1.0

**1.0 means:** the SemVer promise holds (control API, config format and behaviour
are frozen), and someone other than the author can install AnniAudio, set it up
without the TUI or the docs, and use it daily without surprises. The GUI does
everything the TUI's Mixer view does; the TUI stays as the developer tool (logs,
checks, engine, events, API console).

**Goal:** Windows audio, but better, with as few tradeoffs as possible and none
that are noticeable. The own driver's signed single cable is needed for the tester
alpha; the full driver (several cables) comes after 1.0. Virtual cables: detect third-party
ones (VB-Cable, VAC) and recommend one; never bundle them.

### 0.10 — Speed
- [x] Low latency (~30 ms) by default on all outputs — 0.10.0
- [x] Drift correction (adaptive resampling) instead of skipping ahead — 0.10.0
- [x] Measure end-to-end latency — 0.10.1: every output reports the measured
      path inside Windows (`pathMs`, from Windows' timestamps), and the sound
      test (TUI `T`) times a chirp with a mic for what comes after (Bluetooth,
      the speaker, the mic)
- [ ] Target at most 20–30 ms more than plain Windows (Bluetooth adds
      ~150–200 ms by itself, unavoidably). Measured in 0.10.1: a mic to the
      speakers or a cable takes about 67 ms inside Windows with the mixer (2 ms
      capture, 10 at the source, 30 queued, the rest Windows' engine and the
      driver). 0.10.2: automatic latency queues two periods (speakers 61 ms)
      and uses short periods (`IAudioClient3`) on devices that keep time with
      them (25–30 ms). On the desktop PC only the virtual cables offer short
      periods and their driver runs 0.4–4.6 % fast with them, so they fall back;
      the cable's own buffering (its driver settings) is the next lever
- [ ] TUI responsiveness: a key press is visible within 50 ms on a weak laptop.
      0.10.0 measured first: the cost was repainting, not the state messages
      (2 ms each), so no deltas or separate meter stream; instead only changed
      rows and widgets repaint, and blocking work left the UI thread. On the
      desktop PC, key to screen went from 50 ms (median) / 95 ms (90th
      percentile) to 17 / 40 ms with all meters moving; still to check on the
      laptop

### 0.11 — Safety and device following
- [x] Engine watchdog that restarts the engine fast (0.11.0: `anniaudio-engine
      watch`; crash or 15 s without an answer → restart after 1 s, backing off to
      60 s while it keeps failing)
- [x] Automatic fallback of the Windows default output and recording devices to real
      devices on a crash or quit (in one-cable mode anything else means total
      silence), taken back when the engine runs again (0.11.0). The uninstall
      case comes with the installer (0.15)
- [x] "Default headphones/speakers" output targets that follow plugging and
      Bluetooth the way Windows does (0.11.1: the `Automatic output`)
- [x] Per-app volume and mute inside groups (parity with the Windows volume mixer;
      0.11.2: an input's own level, or Windows' per-app volume for apps on a cable)

### 0.12 — GUI technology decision + simple mode
- [x] Choose the GUI technology (0.12.0: WinUI 3 / C# on .NET 10, [decision 0003](decisions/0003-gui-technology.md))
- [x] Simple mode: groups, outputs, meters, mute, scenes (0.12.0; the C# API
      client is shared with the Loupedeck plugin)

### 0.13 — Tray, background, volume keys, setup wizard
- [x] Tray icon and background running (0.13.0: close hides, one GUI per port,
      started hidden at logon)
- [x] Volume keys: catch the media volume keys system-wide (low-level keyboard
      hook) and move the selected group (0.13.1)
- [ ] Fallback for when the hook gets no keys (an elevated app in front): watch
      the one-cable device's endpoint volume, redirect changes to the selected
      group and reset the cable (with single-cable mode in the wizard)
- [x] Own on-screen overlay (0.13.1)
- [x] Group selection: Ctrl + volume key cycles groups and Windows, tray
      submenu, optional "follow the app in front" (0.13.1)
- [ ] First-run wizard: default groups Game / Chat / Music / Media / System, cable
      detection, one-cable mode, mic path
- [ ] Automatic app classification: game install paths (`steamapps\common`, Epic,
      GOG, Xbox), the launcher parent process, Windows' game detection list
      (feasibility to check), built-in rules for well-known apps
- [x] "Copy logs / diagnostics" button in the GUI (no telemetry), early so testers
      can send what went wrong (0.13.0)
- [x] Take the Windows default output back to the cable (0.13.8): in one-cable
      mode, when the default moves away from the cable (a new device, a driver,
      another program), the engine sets the cable as default again, logs it and
      notifies; a setting, on by default. If it moves away again shortly after,
      stop and only report, so it never fights the user or another program.
      Today only the watchdog takes it back, after its own fallback
- [ ] Unknown apps go to the default group (never silent), with an overlay notice
      "X → Group · change"; choices are remembered

#### 0.13.11 to 0.13.20 — clean for the developer
Agreed on 2026-12-22: before 0.14, AnniAudio becomes a clean product for its
developer. No new features. The findings, the rules and the open decisions are in
[POLISH-PLAN.md](POLISH-PLAN.md); this is the order:

- [x] 0.13.11 Security: who may use the API; the DSP check tests the real code
- [x] 0.13.12 Speed: builds, engine, how long the checks take
- [x] 0.13.13 CI (see "CI" below); a quick and a full check
- [ ] 0.13.14 Safety net: crash reports, safe saving, tests with real signals,
      long-running tests
- [ ] 0.13.15 Dead code and leftovers; the server's repeated blocks
- [ ] 0.13.16 The engine's big functions (high risk)
- [ ] 0.13.17 TUI, CLI and tools; one-cable and mic setup move into the engine
- [ ] 0.13.18 Names and folders, nothing else
- [ ] 0.13.19 Sound: limiter, EQ presets, denoise, conversion (high risk)
- [ ] 0.13.20 Documentation, final review, the test checklist, a tag
- [ ] **Gate to 0.14:** the full hardware check passes, and the user has tried every
      function once

The unticked features in the 0.13 list above are not part of these versions. Where
they go is decided together with the rest of the path (round 3 in the plan).

### 0.14 — GUI: full mixer parity with the TUI
Everything the TUI's Mixer view can do, in the GUI: simple mode stays the default,
an **Advanced** view holds the rest. Developer views (Logs, Checks, Engine, Events,
API console) stay TUI-only.
- [ ] Groups: add, rename, delete, colour, cable
- [ ] Outputs: add, remove, latency target, Windows-volume following, the
      Automatic output's device order
- [ ] Inputs: add device and application inputs, per-app level inside groups,
      denoise, EQ preset, spatial position
- [ ] Routing: which inputs feed which group, which groups play on which output,
      send gains per output
- [ ] Apps: assign running apps to groups (one-cable mode), app rules and the
      ignore list
- [ ] Scenes: save, apply, delete; presets
- [ ] Mic path, single-cable mode, Windows default devices
- [ ] Latency and health readouts (path latency, glitches, device state)
- [ ] A parity check: a list of the TUI's mixer actions, each mapped to its GUI
      place, kept in `docs/GUI.md`

### 0.15 — Installer and distribution
- [ ] Installer (technology still open)
- [ ] App code signing (check Microsoft's signing service for individuals; avoids
      SmartScreen warnings)
- [ ] Update notice
- [ ] User docs: getting started, FAQ

### 0.16 — Hardening
- [ ] Resource budget: under 1–2 % CPU when idle, processing paused when silent,
      battery friendly
- [ ] Sleep/resume, format changes, Windows updates resetting defaults, fast user
      switching, anti-cheat games
- [ ] Config format versioning with migration
- [ ] API review: rename oddities (e.g. `POST /api/outputs/master` now also carries
      `latencyMs` and `windowsVolume`), then freeze

### 1.0-rc — Beta
- [ ] Beta testers and daily use; fixes only
- [ ] Closed tester alpha once install is customer-grade: the installer plus the
      own signed driver, so single-cable mode works without a third-party cable
      (decisions 0001, 0002)
- [ ] Mixed tester setups on purpose: no cable at all, Bluetooth headphones,
      USB headset, several outputs
- [ ] Own driver ready for testers: EV certificate and Microsoft attestation
      signing (check whether an individual can get one), safety tests in a VM,
      an uninstaller that removes only what it installed
- [ ] Feedback through one channel (a GitHub issue form or a chat) plus
      diagnostic reports

### CI (safety-critical)
Mostly 0.13.13; the long-running and signal tests are 0.13.14. On v0.13.10 a run takes
about 8 minutes and is green, but skips 184 of 432 tests for want of audio devices.
- [x] A virtual sound device on GitHub's own machines (0.13.13). It plays one output at a
      time, so tests that need two do not run there
- [ ] For those: test devices inside the engine (options in
      [POLISH-PLAN.md](POLISH-PLAN.md), K1)
- [ ] Self-hosted runner in a Hyper-V VM with a virtual cable: GitHub runners have no
      audio devices and skip the audio tests (not the author's daily PC). Only if the two
      ways above are not enough; it must never run a stranger's pull request, since
      the repository is public
- [x] A job summary that lists the skipped tests (0.13.13)
- [ ] Nightly soak test: 30–60 min of sandbox churn, watching for crashes, memory
      growth and lost autosaves
- [ ] Performance budgets that fail CI (idle CPU, buffered latency, API response time)
- [x] ASan build of the engine and unit tests; static analysis (MSVC `/analyze`)
      (0.13.13)
- [ ] Fuzzing of API input
- [x] CodeQL (0.13.13)
- [x] The night run (mutations, memory errors, bundled libraries) and Dependabot (0.13.13)
- [ ] Zero-flake rule: rerun a failure once and report tests that pass on retry,
      never hide them (the 0.9.1 autosave bug looked like a flaky test)
- [ ] Branch protection on `main` requiring CI
- [ ] Later: installer install/uninstall test in a fresh VM
- Failure notifications: GitHub email plus the GitHub mobile app

### After 1.0
- Translations (the GUI is prepared for them from the start)
- Drag-and-drop matrix view in the GUI (the Advanced view in 0.14 covers every
  setting; this is the visual wiring on top)
- Loupedeck action artwork
- Own driver: the signed cable for single-cable mode is needed for the alpha;
  the full driver (several cables, mic path) stays after 1.0
- Per-output HRTF virtualization (Phase 3 Stage D)

---

## Backlog

These are not in scope for the initial build but will be added later:

- Compressor and limiter DSP node
- [x] Per-app routing — detect which app is sending audio and route to a group cable
      (removed in 0.13.3: one-cable mode replaced it)
- VST plugin hosting — use third-party DSP plugins in the chain
- HRTF interpolation — smooth transitions between positions
- Room simulation and reverb node
- AnniWebsite integration — control AnniAudio from the web dashboard
- Non-NVIDIA noise cancellation improvement — better CPU-side model or Whisper-based approach
- Preset cloud sync

---

## Product vision

AnniAudio started as a personal power-tool for routing Windows audio anywhere, but the end goal is a consumer-grade mixer that anyone — gamer, streamer, remote worker — can use without reading a manual. Most users should get a simpler, better audio experience than the built-in Windows 11 Sound settings with no virtual-cable setup visible to them. Enthusiasts keep the full matrix, per-app routing, DSP, REST/SSE API, and TUI. This vision is long-term and informs Phase 5 (simple-by-default UI) and Phase 6 (installer, service, auto-updater).