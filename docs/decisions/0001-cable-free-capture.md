<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0001: Muting an app in Windows also mutes its capture

- **Date:** 2026-12-16
- **Status:** decided
- **Kind:** spike (about an hour, throwaway code)

## Question

Single-cable mode needs a virtual cable so that apps play somewhere nobody
hears. The mixer then captures them and sends them where they belong. We want
testers to get single-cable behaviour without installing a third-party cable.

The mixer can already capture one app by itself (process loopback, an
`application` input). What's missing is a way to stop the same app from also
playing directly on the speakers. The idea: mute the app with Windows' own
per-app volume (`POST /api/applications/volume`, since 0.11.2) and keep
capturing it.

That only works if process loopback captures the app **before** Windows
applies its per-app volume and mute.

## What we tried

- A throwaway tone player plays a 440 Hz sine at amplitude 0.1 on
  `Line 1 (Virtual Audio Cable)`, a cable nobody listens to, so nobody heard it.
- A sandbox mixer captured that player as an `application` input by exe name.
  The input fed a group whose output was Line 1, muted at 0 %.
- With the sandbox's API we set the player's Windows per-app mute and volume
  (only on our own player) and read the input's `peak` for 3 s at each step.

## Result

| Player's Windows per-app setting | Captured peak |
|---|---|
| 100 %, not muted | 0.100 |
| muted | 0.000 |
| 10 % | 0.010 |
| back to 100 % | 0.100 |

Process loopback captures **after** Windows' per-app volume and mute. Muting the
app silences its capture too, and its volume scales the capture exactly.

## Decision

- No cable-free single-cable mode through per-app mute. The idea is closed.
- Single-cable mode keeps needing a virtual cable. For testers and the public
  release that is the own driver (`driver/`): its signing (EV certificate,
  Microsoft attestation signing), safety testing, and an installer that adds
  and removes it cleanly.
- Without a cable the product still works with application inputs (each app
  captured by itself), but apps then stay audible on the default device too.
- Apps' Windows per-app volume affects what the mixer captures. The mixer
  should not use it as a pre-capture control on application inputs. It is
  only for apps that play through a group's cable, as in 0.11.2.

## Repeating it

Build a small WASAPI shared-mode player that writes a sine to a named output
(copy `engine/tests/unit/silent_player.cpp` and write samples instead of
silence), give it a unique exe name, and run the steps above against a
`SandboxMixer`. Use a cable nobody listens to.
