<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio

One install. One config. Full control over your audio.

A system-wide audio processing suite for Windows 11. It ships a live routing matrix (inputs → virtual cables → outputs), a full parametric EQ, CPU-based RNNoise noise cancellation, and HRTF-based spatial audio — all in a single background process with a local REST+SSE control API and a routing matrix that lets you wire audio wherever you want. A virtual WDM audio driver is built in `driver/` but is not yet Microsoft-signed, so daily use currently relies on WASAPI loopback plus third-party virtual cables.

The goal is to replace the fragmented stack of Voicemeeter, RTX Voice, VB-Cable, and Windows Sonic with one cohesive, API-first tool.

Part of the [Anni Ecosystem](https://github.com/KoiNoYume7). Version: see [`VERSION`](VERSION) and the [changelog](CHANGELOG.md).

---

## Status

**Phase 3 — Spatial audio + routing matrix in daily use**

What works today:

- **Live routing matrix** (`AudioMixerMatrix`): any number of inputs → colour-coded groups (virtual cables) → any number of outputs, edited live over a REST + SSE control API with no audio glitches. State autosaves continuously.
- **Per-app routing**: applications are routed to a group's cable via `winappaudiorouter`, or captured directly via **Windows process loopback** (`ActivateAudioInterfaceAsync`), avoiding double audio.
- **Semi-automatic app assignment**: apps landing on the default device are matched against `config/app-rules.json` and auto-routed; unknown apps queue for one-tap assignment instead of being guessed.
- **Per-output send gains and mute**: one group can play at different levels into different outputs (e.g. full on headphones, quiet on speakers) and each output has its own mute.
- **Mic processing**: RNNoise suppression and a "voice" EQ preset run engine-side per input, so the cleaned signal follows the mic through every route (e.g. into Discord via a Mic cable).
- **Scenes**: named level snapshots (volumes, mutes, send gains, output masters) applied instantly by name.
- **Loupedeck plugin** (`integrations/loupedeck/`): a real Logi Actions C# SDK plugin with dials and touch buttons for group/output volume, mute, and scene recall, driven entirely through the control API.
- **HRTF spatial audio**: any input can be positioned in 3D (azimuth/elevation), convolved engine-side against MIT KEMAR HRIRs (FFT overlap-add), with live, glitch-free re-aiming over the API.
- **Autostart at logon** (Task Scheduler logon task, no admin), a Textual **TUI** with mixer and developer tools, **global hotkeys** (`%APPDATA%\AnniAudio\hotkeys.json`), and Phase-0 POCs in `engine/tests/` all still pass.

Not yet finished:

- The virtual driver is **built but not signed**. It cannot load on a normal Windows install without test signing or Microsoft attestation signing. Daily use currently relies on a third-party virtual cable driver plus WASAPI loopback.
- **Per-output spatial virtualization** (a Windows Sonic-style 5.1/7.1 to binaural mix) is the next step for the HRTF engine.
- No graphical mixer and no installer yet.

---

## Requirements

- Windows 11
- Visual Studio 2022 BuildTools (or Community/Professional/Enterprise) with the **Desktop development with C++** workload
- CMake **3.20+**
- Windows SDK (tested with 10.0.26100.0)
- Windows Driver Kit (WDK) — only needed to build the kernel driver
- Git, with submodules support
- Python 3.11+ for the TUI and the test suites

---

## Clone and build

```powershell
git clone -b dev https://github.com/KoiNoYume7/AnniAudio
cd AnniAudio
git submodule update --init --recursive

# The RNNoise model data is not in git; download and extract it once:
cd engine/third_party/rnnoise
curl -L -O https://media.xiph.org/rnnoise/models/rnnoise_data-0a8755f8e2d834eff6a54714ecc7d75f9932e845df35f8b59bc52a7cfe6e8b37.tar.gz
tar -xzf rnnoise_data-0a8755f8e2d834eff6a54714ecc7d75f9932e845df35f8b59bc52a7cfe6e8b37.tar.gz
cd ../../..
```

### Build the user-mode core

```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64
cmake --build build --config Release
```

Built binaries will be in `build/bin/Release/`.

### Build the Phase-0 POCs / manual test tools

The POCs and manual verification tools live in `engine/tests/` and are not built by default.

```powershell
cmake -B build -G "Visual Studio 17 2022" -A x64 -DBUILD_TESTS=ON
cmake --build build --config Release
```

### Run the POCs

```powershell
# EQ frequency response
.\build\bin\Release\poc_eq.exe

# RNNoise noise cancellation
.\build\bin\Release\poc_rnnoise.exe

# WASAPI loopback: renders a 1 kHz sine and verifies it comes back through loopback capture
.\build\bin\Release\poc_wasapi.exe

# HRTF spatializer: verifies the convolution engine + spatial cues against MIT KEMAR,
# and renders hrtf_orbit_48k.wav (a source circling your head) for a listening check.
# Run from the repo root so assets/hrtf/mit_kemar.sofa resolves.
.\build\bin\Release\poc_hrtf.exe

# List all audio endpoints
.\build\bin\Release\anniaudio-engine.exe list
```

### Build the virtual WDM driver

The driver is a separate MSBuild project, not part of the CMake tree.

```powershell
# 1. Create a cable config from the example
copy config\cables.json.example config\cables.json

# 2. Build/sign the driver (generate INF, MSBuild, signtool, inf2cat)
.\driver\tools\build-driver.ps1
```

If the build succeeds you will have:

```
build\driver\release\AnniAudioCable.sys
build\driver\release\AnniAudioCable.inf
build\driver\release\AnniAudioCable.cat
```

See `driver/README.md` for details and `driver/certs/README.md` for certificate setup.

---

## Driver signing

Windows 11 will not load a new kernel-mode driver unless it is **Microsoft-signed**.

### For development

Enable test signing and use a self-signed certificate:

```powershell
.\driver\tools\anniaudio.ps1 dev-mode
# reboot when prompted
.\driver\tools\anniaudio.ps1 install
```

This is free and fine for testing, but many games with anti-cheat will refuse to run while test signing is enabled. Use `gaming-mode` to disable it again:

```powershell
.\driver\tools\anniaudio.ps1 gaming-mode
# reboot when prompted
```

### For distribution or daily gaming use

Submit the driver to the Microsoft Hardware Dev Center for **attestation signing**:

1. Purchase an **EV code signing certificate** (cheapest are around $220–$280/year; DigiCert/GlobalSign are more expensive).
2. Register a Windows Hardware Dev Center account with that EV cert.
3. Submit `AnniAudioCable.sys` + `AnniAudioCable.inf` as a signed `.cab`.
4. Microsoft returns a signed driver package that loads on any Windows 11 machine, even with Secure Boot and anti-cheat enabled.

Attestation signing is a business expense, not a hobby expense. The recommended path is to finish the product, prove users want it, and then pay for the cert from revenue.

---

## Daily use without the driver

The virtual driver is not required to use AnniAudio as a system-wide audio processor. The engine can capture any output via WASAPI loopback, run it through EQ / RNNoise / HRTF, and render it to another device.

```powershell
# List all audio endpoints to find the right names
.\build\bin\Release\anniaudio-engine.exe list

# Start the mixer from an example config
.\build\bin\Release\anniaudio-engine.exe mixer config/mixers/default.json
```

The mixer config (`config/mixers/*.json`) routes any capture/render/loopback endpoint through the `inputs → groups → outputs` matrix. Each input can enable `denoise` (RNNoise), `eqPreset`, or `spatial` HRTF in the JSON. The mixer autosaves continuously to `%APPDATA%\AnniAudio\mixers\main.json`, so runtime state is never lost.

Presets still live in `config/presets/` and define biquad bands (`peak`, `lowshelf`, `highshelf`, `lowpass`, `highpass`, `notch`, `allpass`) for use with `eqPreset` on an input. RNNoise requires a 48 kHz capture source; it will be skipped otherwise.

### Mixer (MIXLINE replacement)

The `mixer` command mixes any number of WASAPI sources into one or more outputs with per-group volume/mute and per-output master. It is designed to replace the Logitech MIXLINE-style workflow.

```powershell
# Run the example mixer
.\build\bin\Release\anniaudio-engine.exe mixer config/mixers/default.json

# 6-strip layout for Loupedeck Live control (Game / Music / Chat / Ext / System / Mic)
.\build\bin\Release\anniaudio-engine.exe mixer config/mixers/loupedeck.json
```

Mixer config files live in `config/mixers/` and describe the full matrix: `inputs` (device or application sources, each with optional `denoise`, `eqPreset`, `spatial`, `azimuth`, `elevation`), `groups` (virtual cables with a fader, mute, colour, optional per-app `cable`, `inputIds`, `outputIds`, per-output `outputGains`, and optional `knobIndex`), and `outputs` (render endpoints with a `master` volume and `muted`). The running mixer autosaves to `%APPDATA%\AnniAudio\mixers\main.json`.

The mixer embeds a local HTTP+SSE control API (bound to `127.0.0.1`, default port `8850`) that any client can drive — see `docs/MIXER-CONTROL-API.md` for the full surface. Three clients ship today: the Textual **TUI** (below), the **Loupedeck plugin** (`integrations/loupedeck/`), and any HTTP client. A graphical mixer GUI is still on the roadmap.

#### TUI

`anniaudio.bat` opens the Textual TUI: a Mixer view to drive the mixer from the
keyboard, plus developer views (Logs, Checks, Engine, Events, API console), in
the shared Anni look and themes (`F2` switches theme). It is a
thin client of the control API, so it never touches audio and can be closed and
reopened at any time without affecting playback.

```powershell
.\start-mixer.bat          # 1. start the mixer (control API on port 8850)
.\anniaudio.bat            # 2. open the TUI (sets up .venv with ..\Anni on first run)
.\anniaudio.bat dev        #    ...or open it on the Logs view
.\anniaudio.bat check      #    run every check headless: lint, build, unit, DSP, API, TUI
```

See `docs/TUI.md` for the views and the full keybinding reference.

#### Dev environment setup

```powershell
.\dev_setup.bat              # interactive, verbose
.\dev_setup.bat -CheckOnly   # check what's missing, no install, no UAC
.\dev_setup.bat -Unattended  # install everything silently
```

Bootstraps the AnniAudio dev toolchain: PowerShell 7 (via `dev_setup.bat` if missing), Git, Python 3, .NET 8 SDK, Visual Studio Build Tools 2022, Windows SDK, and CMake, plus the Python packages of the TUI and test suites. Does **not** install the audio driver — that's covered separately in `driver/tools/anniaudio.ps1`. See `docs/DEV-SETUP.md` for details.

#### Autostart at logon

```powershell
.\install-autostart.bat    # start the mixer hidden at every logon (no admin needed)
.\install-autostart.bat uninstall  # remove it again
.\stop-mixer.bat           # stop a running mixer (e.g. before rebuilding anniaudio-engine)
```

This registers a **Task Scheduler logon task** (`AnniAudioMixer`) that launches `anniaudio-engine.exe mixer` with a hidden window at logon. A logon task is handled outside the Run-key/Startup-folder startup *throttle* — the deliberate "let the desktop settle" delay Windows applies to Run entries — so the mixer comes up around the same time as your other tray apps instead of well after them. It runs at `Limited` (un-elevated) run level as the current interactive user, so **no admin is needed**, and with no execution time limit so a long session is never auto-killed (the Task Scheduler default is 3 days). It deliberately is not a boot-time Windows service: WASAPI audio endpoints only exist inside the user session, so the mixer has to start at logon, not at boot.

The installer also adds an `HKCU\...\Run` entry pointing at the same launcher, purely so the item is visible in **Task Manager → Startup apps** (scheduled tasks never show there). The launcher is single-instance-guarded — it skips if `anniaudio-engine.exe` is already running — so the task and the Run entry can never double-start the mixer. Note that toggling the Task Manager entry off does *not* stop autostart; the scheduled task is the real mechanism, so use `.\install-autostart.bat uninstall` (or disable/remove the `AnniAudioMixer` task in `taskschd.msc`) to fully turn it off.

Config is loaded from `%APPDATA%\AnniAudio\mixers\main.json` (autosaved continuously while running), so a force-stop never loses state.

#### Loupedeck plugin

`integrations/loupedeck/` is a Logi Actions C# SDK plugin (`.NET 8`) that controls the mixer from a Loupedeck / Razer Stream Controller device. It talks only to the control API — no direct audio access — so it stays in sync with the TUI and any other client. Build it with `dotnet build integrations/loupedeck/src/AnniAudioMixerPlugin.csproj -c Release`; a post-build step links it into the Logi Plugin Service and reloads it. Actions:

- **Cable Volume** dial (one per group): turn = volume, press = mute.
- **Output Master** dial (one per output): turn = master volume, press = mute.
- **Mute** touch button (one per group): shows name + level, one-tap toggle.
- **Scene** touch button (one per saved scene): one-tap recall.

The action lists mirror live mixer state, so groups/outputs/scenes appearing, disappearing, or being renamed update the device automatically. If the mixer is not running, the plugin reports an error status.

`anniaudio-engine midi list` / `anniaudio-engine midi <device-hint>` remain available as a standalone diagnostic to inspect raw MIDI messages from any connected controller; it is not used to control the mixer (the Loupedeck plugin above is the supported control surface).

See `docs/ROADMAP.md` for the full breakdown.

---

## Architecture

```
+------------------------------------------------+
|                   AnniAudio                    |
|                                                |
|   +----------+      +----------------------+   |
|   | UI / CLI |      |     REST + SSE       |   |
|   +----+-----+      +-----------+----------+   |
|        +--------------------+   |              |
|                        +----v---v----+         |
|                        | Core Engine |         |
|                        +------+------+         |
|            +-----------+------+------+-----+   |
|         +--v--+    +---v----+    +----v--+ |   |
|         | DSP |    | Spatial|    | Noise | |   |
|         | EQ  |    |  HRTF  |    | Cancel| |   |
|         +-----+    +--------+    +-------+ |   |
|                         |                  |   |
|              +----------v-----------+      |   |
|              |    Routing Matrix    |      |   |
|              +----------+-----------+      |   |
|                         |                  |   |
|              +----------v-----------+      |   |
|              | Virtual WDM Driver   |      |   |
|              +----------+-----------+      |   |
+--------------------------------------------|---+
                           |
                  Windows Audio Stack
                   (WASAPI / WDM)
```

Key components:

- `engine/core/AudioMixerMatrix.cpp` — the routing matrix: inputs, groups (cables), per-output send gains, scenes, and autosave.
- `engine/core/InputProcessor.cpp` — captures one device/loopback/application source and runs capture-side DSP (RNNoise, EQ, HRTF).
- `engine/core/GroupBus.cpp` — mixes processed inputs for a `(group, output)` pair.
- `engine/core/OutputMixer.cpp` — renders the summed groups to a single output endpoint.
- `engine/server/` — local HTTP + SSE (+ experimental WebSocket) control API.
- `engine/dsp/` — `EqChain` (biquad parametric EQ), `NoiseSuppressor` (RNNoise), and `Spatializer` (HRTF FFT overlap-add convolution), built as the `audio_dsp` library and linked into the mixer.
- `engine/app/main.cpp` — CLI entry point (`list`, `mixer`, `midi`, `default`).
- `integrations/loupedeck/` — Loupedeck control plugin.
- `driver/` — WDM PortCls virtual audio driver.
- `driver/tools/anniaudio.ps1` — control panel for driver install, config, and test-signing mode.

Full technical breakdown in `docs/ARCHITECTURE.md`.

---

## Project Structure

```
AnniAudio/
├── engine/                  # C++ mixer (CMake)
│   ├── app/                 #   anniaudio-engine entry point, commands, data paths
│   ├── core/                #   matrix, inputs, buses, outputs (audio_core library)
│   ├── server/              #   REST + SSE control API (audio_server library)
│   ├── dsp/                 #   EQ, RNNoise, HRTF spatializer (audio_dsp library)
│   ├── cli/                 #   anniaudioctl, a command-line API client
│   ├── tests/               #   unit/ (C++ unit tests), Phase-0 POCs and verification tools
│   └── third_party/         #   vendored dependencies (rnnoise, kissfft, libmysofa, ...)
├── src/anniaudio/           # Python package: Textual TUI, API client, sandbox, checks
├── tests/                   # pytest suites: control API (sandbox mixer), TUI, project
├── integrations/loupedeck/  # Loupedeck (Logi Actions C#) plugin
├── driver/                  # Virtual cable WDM driver (MS-PL), its tools/ and certs/
├── config/                  # example mixers, app-rules template, presets (your config is in %APPDATA%)
├── assets/                  # HRTF SOFA data
├── docs/                    # architecture, API, TUI, config, versioning, roadmap
├── tools/                   # repository maintenance (licence headers)
├── *.bat                    # start/stop mixer, TUI, autostart, dev_setup
├── CMakeLists.txt, pyproject.toml, VERSION, CHANGELOG.md
└── LICENSE                  # GPL-3.0-or-later
```

---

## Roadmap Summary

| Phase | Goal | Status |
|---|---|---|
| 0 | Research — proof of concept for every major component | Done |
| 1 | Virtual driver + WASAPI routing — audio flows through AnniAudio | Engine + loopback working; driver unsigned |
| 2 | DSP chain + routing matrix — EQ, RNNoise, per-app routing, scenes, control API, Loupedeck | Working end-to-end |
| 3 | Spatial audio — HRTF convolution | Per-input spatial live in the mixer; per-output virtualization next |
| 4 | API + hotkeys + CLI | Control API + TUI + Loupedeck done; global hotkeys done |
| 5 | UI — graphical mixer | Planned (the TUI covers daily use until then) |
| 6 | Installer, driver signing, packaging | Planned |

Full detail in `docs/ROADMAP.md`.

---

## License

Copyright (C) 2026 KoiNoYume7.

AnniAudio is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. See [`LICENSE`](LICENSE).

The virtual cable driver in `driver/` is derived from Microsoft's sysvad sample
and is distributed separately under the Microsoft Public License
([`driver/LICENSE`](driver/LICENSE)). Bundled third-party components keep their
own licences; see [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md).
