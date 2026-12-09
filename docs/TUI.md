# AnniAudio TUI

`tui/anniaudio_tui` is a [Textual](https://textual.textualize.io/) app: one window
for both mixing and developing. It is a thin client of the mixer control API
(see `docs/MIXER-CONTROL-API.md`). It never touches audio itself, so it can be
closed and reopened without affecting playback, and it stays in sync with any
other connected client (Loupedeck, CLI, a second TUI).

## Launch

```powershell
.\anniaudio-tui.bat                  # Mixer tab, mixer on port 8850
.\anniaudio-tui.bat dev              # same app, opened on the Logs tab
.\anniaudio-tui.bat --port 8851      # another mixer
.\anniaudio-tui.bat check            # run all checks headless (CI-style summary)
.\anniaudio-tui.bat check api tui    # only some suites: lint build dsp api tui
```

The launcher installs `tui/requirements.txt` on first run (Python 3.10+).
Without the launcher: `$env:PYTHONPATH="tui"; python -m anniaudio_tui`.

## Tabs

| Key | Tab | What it is for |
|---|---|---|
| `F1` | Mixer | Groups (virtual cables) and outputs: levels, routing, DSP, scenes |
| `F2` | Logs | Live mixer log with level / component / text filters, follow, pause, export, and reading `logs/mixer.log` directly when the mixer is down |
| `F3` | Tests | Run lint, build, DSP checks, API tests, TUI tests; per-test failures and full output; rerun failed; cancel |
| `F4` | Process | Mixer process info; build; start / stop / restart (asks first: stopping interrupts audio); start a sandbox mixer |
| `F5` | Events | What changed in the mixer state, event by event (meter-only updates hidden) |
| `F6` | API | Send any request to the current mixer and read the pretty-printed response; snippets for common calls |

`Ctrl+T` switches between the live mixer and the sandbox, `Ctrl+P` opens the
command palette, `q` quits. The header shows which mixer you are controlling
(`LIVE` / `SANDBOX`), connection, version, uptime, and a count of failing
inputs/outputs.

### Sandbox

A sandbox is a separate `route_cli mixer` process on a free port with an empty
temporary config. It never touches `config/mixers/main.json` and starts with no
outputs, so nothing is audible until you add one. The API tests use the same
sandbox (outputs muted at 0 %). Per-app routing is disabled in sandbox mode
because it changes system-wide Windows settings.

## Mixer tab keys

The keys match the old curses TUI.

| Key | Action |
|---|---|
| `Tab` | Switch between the groups and outputs panes |
| `↑`/`↓`, `j`/`k`, `PgUp`/`PgDn` | Move |
| `+`/`-` | Volume ±5 % (group, or output master) |
| `v` | Type an exact volume (0–200 %) |
| `m` | Mute / unmute |
| `Enter`/`e` | Expand / collapse a group (shows its inputs and routed apps) |
| `c` | Connect / disconnect the selected group to the highlighted output |
| `x` | Send level of a group into one output (e.g. 100 % headphones, 15 % speakers) |
| `g` | New group |
| `r` | Rename group |
| `C` | Set the group's cable (VAC) for per-app routing |
| `i` | Add a device source (microphone, cable, or loopback of a render device) |
| `a` | Add a running application (or a PID) |
| `o` | Add an output |
| `d`/`Del` | Delete a group / input / output, or unroute an app row |
| `N` / `E` | Denoise (RNNoise) / voice EQ on the selected input row |
| `H` / `Y` | 3D (HRTF) on / aim it (azimuth, optional elevation) |
| `n` | Assign newly detected apps (rules in `config/app-rules.json`) |
| `S` / `s` | Scenes / save preset |
| `R` | Refresh devices and applications |
| `?` | Key help |

The panel below the tables shows details for the selected row, including why
an input or output failed (`audio device '…' not found`, device lost).

## Per-app routing

When a group has a `cable` set, adding an application with `a` routes that
application's Windows output to the cable (via `winappaudiorouter`) and the
mixer captures the cable once. This avoids double audio. Without a cable, the
application is captured via process loopback and is still heard on its
original device.

Windows only applies a per-app route when the app recreates its audio stream.
The Mixer tab says so (`! still on <device>: restart the app to apply`), but only
after the mismatch has lasted 8 s, because apps briefly report sessions on the
old device while starting.

New apps that play on the default device are matched against
`config/app-rules.json`: a rule routes them automatically, unknown apps wait
for `n`. Elevated processes cannot be routed; that is reported, not retried.

## Code layout

| Module | Role |
|---|---|
| `client.py` | `MixerClient` (async httpx, SSE with reconnect), `LatestWins` write coalescing |
| `models.py` | Typed, tolerant views of the API JSON |
| `routing.py` | Per-app routing, app rules, tracked routes (no UI) |
| `checks.py` | Test/build suites shared by the Tests tab and `check` |
| `sandbox.py` | `SandboxMixer` used by tests and the Process tab |
| `mixer_process.py` | Find / start / kill the live mixer |
| `app.py`, `tabs/`, `widgets/` | The Textual UI |

Tests: `tests/api` (control API against a sandbox) and `tests/tui` (client,
helpers, and the app driven with Textual's Pilot). Run them with `python -m
pytest` from the repo root, or from the Tests tab.

## Legacy curses TUI

`scripts/mixer_tui.py` (`mixer-tui.bat`, `cli/anniaudio.ps1 tui`) still works
and uses the same `config/app-rules.json` and `scripts/.routed_apps_<port>.json`
files, so you can switch back and forth. It is due to be retired once the
Textual app has replaced it in daily use.
