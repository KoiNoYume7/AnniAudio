<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# AnniAudio — Scripts and Batch Files

Day-to-day operations are batch files at the repo root. Everything that
builds, signs or installs the virtual cable driver lives in `driver/tools/`.

## Day-to-day (root `.bat` files)

| File | What it does |
|---|---|
| `start-mixer.bat` | Launch the mixer under its watchdog (`anniaudio-engine watch`, see [BUILDING.md](BUILDING.md)) on `%APPDATA%\AnniAudio\mixers\main.json` and the default control API port (`8850`) |
| `stop-mixer.bat` | Ask the mixer to stop (`POST /api/shutdown`; the watchdog stops with it and puts the Windows defaults on real devices), then force-stop any `anniaudio-engine.exe` still running after 10 s (autosave means state is preserved) |
| `anniaudio.bat` | The Textual TUI (mixer + developer tools); `dev` opens on the Logs tab, `check` runs the checks headless (`check quick`: the quick ones). Installs the `anniaudio` Python package on first run |
| `anniaudio-gui.bat` | The GUI ([GUI.md](GUI.md)); builds it with `dotnet build gui/AnniAudio.slnx` on first start (needs the .NET 10 SDK). Arguments pass through (`--port`, `--theme`) |
| `install-autostart.bat` | Register a Task Scheduler logon task (`AnniAudioMixer`, un-elevated, user session) so the mixer starts at logon ahead of the Run-key throttle, plus the GUI hidden in the tray if it is built; also adds an `HKCU\...\Run` entry for Task Manager visibility. Pass `uninstall` to remove everything |
| `dev_setup.bat` | One-time developer environment bootstrap (toolchain and Python packages) |

## Developer tools (`tools/`)

| File | What it does |
|---|---|
| `tools/license_headers.py` | `--check` lists files without the copyright/licence header; `--fix` adds it |
| `tools/clang_format.py` | `--check` / `--fix` the engine's C++ formatting (`.clang-format`) |
| `tools/rnnoise_model.ps1` | Download, check and unpack RNNoise's trained model (needed once before the first build) |
| `tools/bundled_libs.py` | Look for security notices and newer releases of the libraries in `engine/third_party` |
| `tools/mutation_check.py` | Break the code on purpose, one way at a time, and see that a test notices ([TESTING.md](TESTING.md#the-mutation-check)) |
| `tools/engine_load.py` | Measure the engine's processor time under a fixed load ([TESTING.md](TESTING.md#measuring-the-engines-processor-time)) |

## Driver build / signing / install (`driver/tools/`)

| File | What it does |
|---|---|
| `driver/tools/anniaudio.ps1` | Control panel for the driver: `install`, `uninstall`, `dev-mode`, `gaming-mode`, `config`, `status`, `build`, `version`, `restore-default`, `tui` |
| `driver/tools/build-driver.ps1` | Generate INF, build the driver project, sign `.sys`/`.cat` with the configured certificate |
| `driver/tools/install-cert.ps1` | Import the self-signed test certificate into the trust stores |
| `driver/tools/install-driver.ps1` | Use `devcon` to install each configured cable device |
| `driver/tools/uninstall-driver.ps1` | Disable/remove installed driver devices |
| `driver/tools/generate-inf.ps1` | Generate `AnniAudioCable.inf` from `config/cables.json` and the template |

## Windows mode toggles

| File | What it does |
|---|---|
| `driver/tools/dev-mode.ps1` | Enable Windows test signing mode (reboot required) |
| `driver/tools/gaming-mode.ps1` | Disable test signing mode (reboot required) |
| `driver/tools/restore-default.ps1` | Set a chosen render device as the default endpoint |
| `driver/tools/toggle-device.ps1` | Enable or disable an audio endpoint by name |

## Diagnostics

| File | What it does |
|---|---|
| `driver/tools/diagnose-audio.ps1` | Print endpoint state, default device, and cable assignments for troubleshooting |

## Shared library

| File | What it does |
|---|---|
| `driver/tools/lib/config.ps1` | Common path helpers used by the build/driver scripts (see `Get-AnniConfigPath`, `Get-AnniBuildDir`, `Get-DevConPath`, `Get-CertificateThumbprint`) |
| `..\Anni\powershell\AnniLog` | Shared logging module (from the Anni repository) imported by `build-driver.ps1` and `dev_setup.ps1`; `ANNI_ROOT` overrides where Anni is |

## Certificates

Code signing uses `driver/certs/AnniAudio.pfx` for the driver and `driver/certs/AnniAudio.cer` for the
thumbprint lookup. See `driver/certs/README.md`.
