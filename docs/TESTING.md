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
| Audio signal | The sound itself: a signal goes in and comes out at the right level, on the right outputs, without gaps | the mixing path with fake capture devices (`test_group_bus.cpp`: sum, group level, mute, mono, removed input; 0.13.5), drift and resampling (`test_drift_reader.cpp`), the engine's EQ, denoise and 3D code (`engine/tests/dsp`, `check dsp`; until 0.13.11 that check ran old programs with their own copy of the EQ) | in place without devices; audible audio through a real cable only with the user's OK |
| Fault injection | Failures from outside: a device that fails to open, is slow to open, disappears and comes back; an interrupted config write; a malformed config; a port in use | `tests/api/test_over_time.py` (0.13.5) with the test hooks (`--test-hooks`, `POST /api/test/*`: device lost, open failing or slow, crash in a save), missing devices (`test_device_recovery.py`), entries of the wrong type (`test_everyday.py`), the watchdog (`test_watchdog.py`), `test_robustness.py` | 0.13.4 and 0.13.5 |
| Over time | Faults that repeat or overlap: a device lost five times in a row, an app that quits and starts again (one-cable mode), several clients at once with a state stream listening | `test_over_time.py`, `test_single_cable.py` | 0.13.5 |

Before releases (and after versions that touch device handling) a guided
**hardware check** covers what no automatic test can: real Bluetooth, sleep
and wake, USB unplugging, a call in headset mode, a restart of the Windows
audio service. Its steps and expected results are data in
`config/hardware-check.json` (loaded and checked by
`src/anniaudio/hardware_check.py`, which lists the checks a step can expect).
The runner (TUI Checks view `h`, or `anniaudio.bat hardware-check`; see
`docs/TUI.md`) watches the live mixer read-only and judges each step; its
judging is tested with made-up snapshots and against a sandbox whose output a
test hook unplugs (`tests/tui/test_hardware_runner.py`). On its first run it
found that every unplug was logged as an error (fixed in 0.13.7).

### Deliberately left out

- **Every combination of situations and actions.** It would multiply run time
  without matching a real failure; situations are picked per action by risk.
- **Tests against the live mixer or the user's devices.** Automatic tests
  never change the Windows default output or volumes and never play sound.
  Every engine a test starts runs with `--no-default-changes` (0.13.8), so a
  sandbox refuses default changes; tests of a guard like that use a device
  name that does not exist, so a broken guard fails the test without changing
  anything. One-cable mode's keeper is tested as pure logic
  (`test_default_keeper.cpp`).
- **The sound test** (`runSoundTest`) makes a sound, so tests only check its
  refusals.
- **The GUI's look** beyond the off-screen screenshots and the rows they show.

### Measuring the engine's processor time

`python tools/engine_load.py [engine.exe ...]` (about 50 s per engine) runs a sandbox
with a load that is always the same: four silent players on a free virtual cable and
one group on up to two muted outputs, first alone, then with a GUI's and a TUI's
requests. It prints percent of one core, by thread name. Give it two engines to
compare them; `--budget 10` fails above 10 %. It is not part of `check`: other work
on the PC changes the result, so run it on its own.

### Known holes (no test notices these yet)

- **Device opens outside the maintenance pass** (adding an output, changing
  its latency): they still open under the lock on purpose (see
  `docs/ARCHITECTURE.md`); the open hooks only cover the maintenance pass.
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
a time, builds, runs its tests and undoes it. The Python package is copied
too: a breakage in a file under `src/` (the TUI, its client and routing)
needs no build, and the tests import the copy (`PYTHONPATH`), never the
package the user's TUI runs from. It reports which tests caught
each one; a breakage that survives is a hole, and the exit code is 1.

**Every bug fix adds its mutation**: the change that brings the bug back,
with the test that now catches it. A hole no test can catch yet is marked with
the reason and the patch that closes it.
