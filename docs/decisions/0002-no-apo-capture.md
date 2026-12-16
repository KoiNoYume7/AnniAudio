<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0002: No capture through an Audio Processing Object (APO)

- **Date:** 2026-12-16
- **Status:** decided
- **Kind:** desk review, no spike (rejected before any code)

## Question

After [0001](0001-cable-free-capture.md) closed the per-app-mute route: could
the mixer cut into Windows' own audio chain instead of needing a virtual
cable? Windows loads Audio Processing Objects (APOs, effect DLLs) into its
audio engine (`audiodg.exe`) for each device. There are per-stream effects
(SFX) and effects on the device's mix (MFX/EFX). An APO could hand the audio
to the mixer and pass silence on. Equalizer APO shows that third-party APOs
can be loaded.

## Why not

- **No supported install.** Microsoft supports APOs only inside a device
  maker's driver package. Third-party tools register theirs by writing the
  device's registry entries directly. Windows feature updates and vendor
  driver updates re-register devices and silently remove them.
- **It can switch off by itself.** With "audio enhancements" off for a device
  (by its driver or by the user), Windows loads no APO. Some Bluetooth and USB
  devices don't run third-party effects reliably.
- **It can't separate apps.** A device-level APO sees only the mix. A
  per-stream APO most likely isn't told which process a stream belongs to.
  And the mixer plays on that same device, so the APO would have to let
  exactly the mixer's own stream through.
- **A failure hits all sound.** The APO runs inside Windows' audio engine. A
  crash or a slow DLL means crackling or silence for every app.
- **It still needs admin rights to install**, so it doesn't spare the
  installer any work compared to a driver.

Best case: it works on many PCs until an update removes it. That falls short
of the bar for testers, who should get a product, not a workaround.

## Decision

- No APO route. With 0001, there's no cable-free single-cable mode.
- Single-cable mode's cable becomes the own driver (`driver/`). It needs:
  - signing (an EV code-signing certificate and Microsoft's attestation
    signing; check early whether an individual can get one),
  - safety testing in the Hyper-V VM,
  - an installer that adds it and an uninstaller that removes it, touching
    only what it installed.
- Testers who need single-cable mode wait for that, or use a cable they
  already have.
