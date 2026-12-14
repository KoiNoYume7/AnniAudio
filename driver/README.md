<!--
AnniAudio Cable - virtual audio cable driver for AnniAudio
Copyright (C) 2026 KoiNoYume7
Portions Copyright (c) 2015 Microsoft (Windows-driver-samples, audio/sysvad)

Licensed under the Microsoft Public License (MS-PL); see driver/LICENSE.

SPDX-License-Identifier: MS-PL
-->

# AnniAudio Virtual WDM Driver

`driver/` contains the Windows Driver Model (WDM) / PortCls virtual audio driver
that creates `AnniAudio Cable` render/capture devices in Windows.

## What it does

- Creates one or more virtual audio cable device instances in the system.
- Each cable exposes both a **render** endpoint (apps can play into it) and a
  **capture** endpoint (AnniAudio can read from it).
- Built from Microsoft's `sysvad` sample driver (MS-PL, see `LICENSE` in this folder) and stripped to the
  essentials for loopback-style virtual cables.

## Files

- `AnniAudioCable.vcxproj` — Visual Studio driver project
- `AnniAudioCable.inf.in` — INF template; `driver/tools/generate-inf.ps1` produces
  the final `AnniAudioCable.inf` from `config/cables.json`
- `*.cpp` / `*.hpp` / `*.h` — driver source

## Build requirements

- Visual Studio 2022 with the **Windows Driver Kit (WDK)** installed
- `config/cables.json` created from `config/cables.json.example`
- A code-signing certificate for `.sys`/`.cat` (see `certs/README.md` and
  `driver/tools/build-driver.ps1`)

## Build

```powershell
copy config\cables.json.example config\cables.json
.\driver\tools\build-driver.ps1
```

If the build succeeds:

```
build\driver\release\AnniAudioCable.sys
build\driver\release\AnniAudioCable.inf
build\driver\release\AnniAudioCable.cat
```

## Development install

Windows 11 only loads kernel drivers that Microsoft has signed. For development,
enable **test signing** and use the self-signed certificate in `certs/`.
`driver/tools/anniaudio.ps1` wraps the individual scripts:

```powershell
.\driver\tools\anniaudio.ps1 dev-mode      # enable test signing; reboot when prompted
.\driver\tools\anniaudio.ps1 install       # generate the INF, build, trust the test cert, install each cable
.\driver\tools\anniaudio.ps1 status        # what is installed
.\driver\tools\anniaudio.ps1 uninstall
.\driver\tools\anniaudio.ps1 gaming-mode   # disable test signing again; reboot when prompted
```

Many games with anti-cheat refuse to start while test signing is on, which is
what `gaming-mode` is for. Test the driver in a virtual machine (Hyper-V) rather
than on your daily machine. The individual scripts are listed in
[docs/SCRIPTS.md](../docs/SCRIPTS.md).

## Distribution

To load on a normal Windows 11 install (Secure Boot, anti-cheat), the driver must
be **Microsoft attestation signed**:

1. Buy an **EV code signing certificate** (roughly $220–$280 a year at the low end).
2. Register a Windows Hardware Dev Center account with it.
3. Submit `AnniAudioCable.sys` and `AnniAudioCable.inf` as a signed `.cab`.
4. Microsoft returns a signed package that loads on any Windows 11 machine.

That cost is why the driver waits until the rest of the product is ready.

## Current status

The driver builds, but it is **not signed**, so it is not part of daily use. The
mixer works without it: it captures applications per process and devices via
WASAPI. The planned single-cable mode and the installer will use this driver once
it is attestation-signed (see [docs/ROADMAP.md](../docs/ROADMAP.md)).
