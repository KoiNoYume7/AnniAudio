<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Testing strategy

How to run the suites is in [BUILDING.md](BUILDING.md#checks). This page says
what the tests are for and where the gaps are.

**The measure is how hard it is to break AnniAudio without a test failing**,
not how many tests pass. So every safeguard is built around a concrete way
things fail, and it is proven by breaking the engine on purpose
([mutation check](#the-mutation-check)).

## Rules for tests

- **Deterministic.** No check depends on timing or on formatting. Wait for a
  condition (`wait_for`, `synced`), never for a fixed time; compare what a
  file *means* (parsed JSON, the fields the user set), never its bytes.
- **Flaky is failing.** A new test runs 20 times in a row before a handover;
  one failed run counts as a failure, and the cause is fixed, not retried.
- **Chosen by risk, not by combination.** Each action runs in the situations
  that could break it (an unplugged output, a cable that is also an output, an
  app that is not running, an old config), not in every combination.
- **Safe.** Sandbox mixers on their own port, outputs muted at 0 %, no Windows
  default or volume changes, silence only and only on the test cable; the live
  mixer is never touched. Details in [CLAUDE.md](../CLAUDE.md#run--verify).

## The six layers

| Layer | What it catches | Where | State |
|---|---|---|---|
| Unit | Wrong logic in one piece (drift control, ring buffer, follow order, app assignment, JSON checks) | `engine/tests/unit` (`check unit`), `tests/tui` for the Python side, the C# client tests | in place |
| Invariants | Rules that hold after **any** action: groups name only known outputs and inputs, every open output mixes each group routed to it (`mixingGroups`), the saved config means the same as the state, a group the action did not touch is unchanged, a refused request changes nothing | `check_invariants` and `refused` in `tests/api/test_everyday.py`, run after every everyday test | 0.13.3, `mixingGroups` 0.13.4 |
| API | Each endpoint's contract: fields, refusals, error messages | `tests/api/test_*.py` (`check api`) | in place |
| Scenario | Everyday actions in realistic situations (route, levels, mute, add/remove, scenes, one-cable mode, mic path, restart) | `tests/api/test_everyday.py` | 0.13.3 |
| Audio signal | The sound itself: a signal goes in and comes out at the right level, on the right outputs, without gaps | DSP checks only (`check dsp`, offline) | **gap: 0.13.5**, with fake devices; audible audio through a real cable only with the user's OK |
| Fault injection | Failures from outside: a device that fails to open, disappears and comes back, an interrupted config write, a malformed config, a port in use | partly: missing devices (`test_device_recovery.py`), a playing output losing its device (`POST /api/test/device-lost`, engine started with `--test-hooks`; 0.13.4), entries of the wrong type in the config (0.13.4), the watchdog (`test_watchdog.py`), `test_robustness.py` | **gap: 0.13.5** (fake devices, slow device opens, faults over time, several clients at once, a config that is not JSON) |

Before releases (and after versions that touch device handling) a guided
**hardware check** covers what no automatic test can: real Bluetooth, sleep
and wake, USB unplugging. Its steps and expected results are defined in
0.13.5, and the guided runner in the TUI comes in 0.13.7.

### Deliberately left out

- **Every combination of situations and actions.** It would multiply run time
  without matching a real failure; situations are picked per action by risk.
- **Tests against the live mixer or the user's devices.** Automatic tests
  never change the Windows default output or volumes and never play sound.
- **The sound test** (`runSoundTest`) makes a sound, so tests only check its
  refusals.
- **The GUI's look** beyond the off-screen screenshots and the rows they show.

### Known holes (no test notices these yet)

- **A slow device open holding the mixer lock** (0.13.4 moved device opens in
  the maintenance pass out of the lock): no test makes a device slow to open.
  Needs fake devices (0.13.5).
- **A change made by the maintenance thread while stopping** (0.13.4 stops it
  before the last save): no test stops the engine in the middle of a pass.

## The mutation check

```powershell
python tools/mutation_check.py            # all mutations (about half an hour)
python tools/mutation_check.py --list
python tools/mutation_check.py no-autosave
```

`tools/mutations.py` lists deliberate breakages: each one brings back a bug
that happened, or one that easily could, and names the tests that must fail.
The tool builds a scratch copy of the engine (never the working tree or
`build/`), checks that the unbroken copy passes, then applies one breakage at
a time, builds, runs its tests and undoes it. It reports which tests caught
each one; a breakage that survives is a hole, and the exit code is 1.

**Every bug fix adds its mutation**: the change that brings the bug back,
with the test that now catches it. A hole no test can catch yet is marked with
the reason and the patch that closes it.
