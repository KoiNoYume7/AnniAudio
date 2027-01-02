# AnniAudio - system-wide audio mixer for Windows 11
# Copyright (C) 2026 KoiNoYume7
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Real sound through the whole engine, on test devices (no sound card needed, and
nothing to hear): known tones go in, what the outputs played is measured."""

from __future__ import annotations

import itertools
import json
import shutil
import threading
import time

import httpx
import pytest
from helpers import find, state, wait_for
from signals import (
    CABLE,
    HEADPHONES,
    LEVEL,
    MIC,
    SPEAKERS,
    VOICE,
    fit,
    loudest,
    played,
    record,
    since,
)

from anniaudio.sandbox import SandboxMixer

NOISE = 0.001  # -60 dB: what may be left beside a tone
CLOSE = 0.01  # levels agree to 1 %


@pytest.fixture(scope="module")
def engine():
    with SandboxMixer(test_devices=True) as sb:
        yield sb


@pytest.fixture
def api(engine):
    with httpx.Client(base_url=engine.base_url, timeout=30) as c:
        s = state(c)
        for g in s["groups"]:
            c.delete(f"/api/groups/{g['id']}")
        for i in s["inputs"]:
            c.delete(f"/api/inputs/{i['id']}")
        for o in s["outputs"]:
            c.request("DELETE", "/api/outputs", json={"name": o["name"]})
        for name, level in ((MIC, LEVEL), (VOICE, LEVEL), (CABLE, 0)):
            device(c, name, connected=True, ppm=0, level=level)
        for name in (SPEAKERS, HEADPHONES):
            device(c, name, connected=True, ppm=0)
        c.post("/api/test/device-open", json={"fail": 0, "delayMs": 0})
        yield c
    assert engine.alive(), engine.output()


def device(api, name, **change):
    r = api.post("/api/test/device", json={"name": name, **change})
    assert r.status_code == 200, r.text


def add_output(api, name, **settings):
    r = api.post("/api/outputs", json={"name": name})
    assert r.status_code == 201, r.text
    r = api.post(
        "/api/outputs/master", json={"name": name, "volume": 100, "muted": False, **settings}
    )
    assert r.status_code == 200, r.text


def add_input(api, source, **settings):
    r = api.post("/api/inputs", json={"name": source, "source": source, **settings})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add_group(api, name, inputs, outputs, **settings):
    gid = api.post("/api/groups", json={"name": name}).json()["id"]
    r = api.patch(
        f"/api/groups/{gid}",
        json={"inputIds": inputs, "outputIds": outputs, "volume": 100, **settings},
    )
    assert r.status_code == 200, r.text
    return gid


def settle(api, *outputs):
    """Let the outputs play for a moment: volume ramps and the first fill are over."""
    for o in outputs or (SPEAKERS,):
        record(api, o, 0.3)


def test_a_microphone_arrives_unchanged(api):
    add_output(api, SPEAKERS)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    left, right = record(api, SPEAKERS, 1)
    for side, own, other in ((left, 440, 660), (right, 660, 440)):
        (level, crossed), rest = fit(side, own, other)
        assert level == pytest.approx(LEVEL, rel=CLOSE)
        assert crossed < NOISE, "left and right are mixed up"
        assert rest < NOISE


def test_every_volume_on_the_way_counts(api):
    add_output(api, SPEAKERS, volume=50)
    iid = add_input(api, MIC)
    gid = add_group(api, "Main", [iid], [SPEAKERS], volume=60, outputGains={SPEAKERS: 70})
    assert api.patch(f"/api/inputs/{iid}", json={"volume": 80}).status_code == 200
    settle(api)
    (level,), rest = fit(record(api, SPEAKERS, 0.5)[0], 440)
    assert level == pytest.approx(LEVEL * 0.8 * 0.6 * 0.7 * 0.5, rel=CLOSE)
    assert rest < NOISE
    for path, mute in (
        (f"/api/inputs/{iid}", {"muted": True}),
        (f"/api/groups/{gid}", {"muted": True}),
    ):
        assert api.patch(path, json=mute).status_code == 200
        settle(api)
        assert loudest(record(api, SPEAKERS, 0.2)[0]) == 0
        assert api.patch(path, json={"muted": False}).status_code == 200
        settle(api)
        assert loudest(record(api, SPEAKERS, 0.2)[0]) > 0.03


def test_two_outputs_get_their_own_mix(api):
    add_output(api, SPEAKERS)
    add_output(api, HEADPHONES)
    mic, voice = add_input(api, MIC), add_input(api, VOICE)
    sends = {SPEAKERS: 100, HEADPHONES: 25}
    add_group(api, "Both", [mic], [SPEAKERS, HEADPHONES], outputGains=sends)
    add_group(api, "Private", [voice], [HEADPHONES])
    settle(api, SPEAKERS, HEADPHONES)
    (mic_level, voice_level), rest = fit(record(api, SPEAKERS, 0.5)[0], 440, 1000)
    assert mic_level == pytest.approx(LEVEL, rel=CLOSE)
    assert voice_level < NOISE and rest < NOISE
    for side, tone in zip(record(api, HEADPHONES, 0.5), (440, 660), strict=True):
        (mic_level, voice_level), rest = fit(side, tone, 1000)
        assert mic_level == pytest.approx(LEVEL / 4, rel=CLOSE)
        assert voice_level == pytest.approx(LEVEL, rel=0.03)
        assert rest < 0.003  # converting 44.1 kHz leaves a little (0.13.19)


def test_two_groups_with_the_same_microphone_add_up(api):
    add_output(api, SPEAKERS)
    mic = add_input(api, MIC)
    add_group(api, "One", [mic], [SPEAKERS])
    add_group(api, "Two", [mic], [SPEAKERS])
    settle(api)
    left, _ = record(api, SPEAKERS, 0.5)
    # Each group reads the microphone at its own pace, so the two may be a hair
    # apart: a little less than twice as loud, and never a second tone.
    (level,), _ = fit(left, 440)
    assert LEVEL * 1.5 < level <= LEVEL * 2 * (1 + CLOSE)


def test_too_loud_is_held_below_full_scale(api):
    add_output(api, SPEAKERS, volume=200)
    device(api, MIC, level=1.0)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    for side in record(api, SPEAKERS, 0.5):
        assert 0.9 < loudest(side) < 0.99


def test_volume_changes_do_not_click(api):
    add_output(api, SPEAKERS)
    iid = add_input(api, MIC)
    add_group(api, "Main", [iid], [SPEAKERS])
    settle(api)
    start = played(api, SPEAKERS)
    for volume in (20, 100, 0, 100):
        assert api.patch(f"/api/inputs/{iid}", json={"volume": volume}).status_code == 200
        time.sleep(0.1)  # read once per packet, every 10 ms
    record(api, SPEAKERS, 0.2)
    left, _ = since(api, SPEAKERS, start)
    quietest = min(max(map(abs, left[i : i + 480])) for i in range(0, len(left) - 480, 480))
    assert quietest == 0 and max(map(abs, left[-4800:])) > LEVEL * 0.9, "the changes are not in it"
    # The steepest a 440 Hz tone gets between two samples, and a little for the ramp.
    steepest = max(abs(b - a) for a, b in itertools.pairwise(left))
    assert steepest < LEVEL * 2 * 3.1416 * 440 / 48000 * 1.2


@pytest.mark.parametrize("ppm", [-1500, 1500])
@pytest.mark.slow
def test_clocks_that_drift_leave_no_gap(api, ppm):
    """Every sound card has its own idea of a second. They differ by up to 300 ppm; with
    1500 the 20 ms in reserve would be gone in 14 s, were they not corrected."""
    add_output(api, SPEAKERS)
    device(api, SPEAKERS, ppm=ppm)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    before = find(state(api)["outputs"], name=SPEAKERS)
    assert fit(record(api, SPEAKERS, 18)[0], 440)[1] < NOISE
    after = find(state(api)["outputs"], name=SPEAKERS)
    assert after["underruns"] == before["underruns"]
    assert after["glitches"] == before["glitches"]


def test_an_unplugged_output_plays_on_when_it_is_back(api):
    add_output(api, SPEAKERS)
    add_output(api, HEADPHONES)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS, HEADPHONES])
    settle(api, SPEAKERS, HEADPHONES)
    device(api, HEADPHONES, connected=False)
    offline = lambda: find(state(api)["outputs"], name=HEADPHONES)["status"] == "offline"  # noqa: E731
    assert wait_for(offline, timeout=20)
    left, _ = record(api, SPEAKERS, 0.5)
    assert fit(left, 440)[1] < NOISE, "the other output noticed"
    device(api, HEADPHONES, connected=True)
    assert wait_for(lambda: not offline(), timeout=20)
    settle(api, HEADPHONES)
    (level,), rest = fit(record(api, HEADPHONES, 0.5)[0], 440)
    assert level == pytest.approx(LEVEL, rel=CLOSE) and rest < NOISE


def test_an_unplugged_microphone_is_silent_and_comes_back(api):
    add_output(api, SPEAKERS)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    device(api, MIC, connected=False)
    status = lambda: find(state(api)["inputs"], name=MIC)["status"]  # noqa: E731
    assert wait_for(lambda: status() == "offline", timeout=20)
    settle(api)
    assert loudest(record(api, SPEAKERS, 0.2)[0]) == 0
    device(api, MIC, connected=True)
    assert wait_for(lambda: status() == "active", timeout=20)
    settle(api)
    (level,), rest = fit(record(api, SPEAKERS, 0.5)[0], 440)
    assert level == pytest.approx(LEVEL, rel=CLOSE) and rest < NOISE


@pytest.mark.parametrize(("failing", "within"), [(0, 4.5), (1, 11)])
@pytest.mark.slow
def test_a_microphone_plugged_in_again_is_used_at_once(api, failing, within):
    """It waited for the next try, up to a minute after a long absence; an output
    that comes back never did. When the driver is not ready yet at the first try,
    the next one is soon."""
    add_output(api, SPEAKERS)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS])
    status = lambda: find(state(api)["inputs"], name=MIC)["status"]  # noqa: E731
    assert wait_for(lambda: status() == "active")
    device(api, MIC, connected=False)
    assert wait_for(lambda: status() == "offline", timeout=20)
    time.sleep(5)  # tried again and failed: the next try is in 10 s
    assert api.post("/api/test/device-open", json={"fail": failing}).status_code == 200
    device(api, MIC, connected=True)
    assert wait_for(lambda: status() == "active", timeout=within)


def test_a_cable_carries_the_sound_on(api):
    """Mic -> cable -> its recording side -> speakers, as the mic path does."""
    add_output(api, CABLE)
    add_output(api, SPEAKERS)
    add_group(api, "To the cable", [add_input(api, MIC)], [CABLE])
    add_group(api, "From the cable", [add_input(api, CABLE)], [SPEAKERS])
    settle(api)
    (level,), rest = fit(record(api, SPEAKERS, 0.5)[0], 440)
    assert level == pytest.approx(LEVEL, rel=CLOSE) and rest < NOISE


def test_the_3d_direction_is_heard_on_the_right_side(api):
    add_output(api, SPEAKERS)
    iid = add_input(api, VOICE, spatial=True, azimuth=90, elevation=0)
    add_group(api, "Main", [iid], [SPEAKERS])

    def balance():
        settle(api)
        left, right = record(api, SPEAKERS, 0.3)
        return fit(left, 1000)[0][0] / fit(right, 1000)[0][0]

    one_side = balance()
    r = api.post(f"/api/inputs/{iid}/direction", json={"azimuth": -90, "elevation": 0})
    assert r.status_code == 200
    other_side = balance()
    assert max(one_side, other_side) > 1.5 and min(one_side, other_side) < 1 / 1.5, (
        one_side,
        other_side,
    )


def test_the_sound_test_measures_a_cable(api):
    """The sound test plays a chirp and listens. Here the "speaker" is a cable and
    the "mic" its other end: every chirp is heard, and nothing comes in between."""
    add_output(api, CABLE)
    # The test clock is a thread: on a busy machine it runs late, and what it loses
    # counts as time on the way. How exact the sound test is shows on real devices.
    for _ in range(3):
        r = api.post(
            "/api/outputs/sound-test",
            json={"name": CABLE, "input": CABLE, "level": 30},
            timeout=60,
        )
        assert r.status_code == 200, r.text
        result = r.json()
        assert result["ok"], result
        assert result["heard"] == result["repeats"] == 3
        if abs(result["afterWindowsMs"]) < 50 and result["spreadMs"] < 1:
            return
    raise AssertionError(result)


def test_the_sound_test_says_when_the_microphone_is_silent(api):
    """A mic muted by a key or blocked by Windows gives silence, not an error; the
    advice was to turn the volume up."""
    add_output(api, CABLE)
    device(api, MIC, level=0)
    r = api.post(
        "/api/outputs/sound-test", json={"name": CABLE, "input": MIC, "level": 30}, timeout=60
    )
    assert r.status_code == 200, r.text
    assert not r.json()["ok"] and "records only silence" in r.json()["error"]


def test_a_slow_new_output_does_not_disturb_the_others(api):
    """Adding a device that takes seconds to open (a waking headset): what plays goes
    on without a gap and the API answers."""
    add_output(api, SPEAKERS)
    add_group(api, "Main", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    assert api.post("/api/test/device-open", json={"delayMs": 1500}).status_code == 200
    try:
        added = []
        t = threading.Thread(
            target=lambda: added.append(api.post("/api/outputs", json={"name": HEADPHONES}))
        )
        start, first = time.monotonic(), played(api, SPEAKERS)
        t.start()
        slowest = 0.0
        while t.is_alive():
            before = time.monotonic()
            state(api)
            slowest = max(slowest, time.monotonic() - before)
            time.sleep(0.02)
        took = time.monotonic() - start
    finally:
        api.post("/api/test/device-open", json={"delayMs": 0})
    assert added[0].status_code == 201 and took >= 1.5
    assert slowest < 1.0, f"a request took {slowest:.1f} s while the device opened"
    left, _ = since(api, SPEAKERS, first)
    assert len(left) > 48000
    assert fit(left, 440)[1] < NOISE, "the sound had a gap"


def test_stopping_while_a_device_opens_keeps_every_change():
    """The engine stops while its maintenance thread is still opening a device: it
    waits for that, saves what was changed last, and ends cleanly."""
    config = {
        "inputs": [],
        "groups": [{"id": 1, "name": "Main", "inputIds": [], "outputIds": [HEADPHONES]}],
        "outputs": [{"name": HEADPHONES}],
    }
    sb = SandboxMixer(test_devices=True, config=config, keep_dir=True)
    with httpx.Client(base_url=sb.base_url, timeout=30) as c:
        try:
            sb.start()
            device(c, HEADPHONES, connected=False)
            status = lambda: state(c)["outputs"][0]["status"]  # noqa: E731
            assert wait_for(lambda: status() == "offline", timeout=20)
            assert c.post("/api/test/device-open", json={"delayMs": 4000}).status_code == 200
            device(c, HEADPHONES, connected=True)
            time.sleep(2.5)  # a pass every 2 s: it is inside the 4 s of opening now
            assert status() == "offline"
            assert c.patch("/api/groups/1", json={"volume": 37}).status_code == 200
            assert sb.stop(timeout=20) == 0
            # Not by the clock: on a busy PC stopping alone takes that long.
            log = sb.log_path.read_text(encoding="utf-8", errors="replace")
            assert "available again" in log, "it did not wait for the thread that opens"
            saved = json.loads(sb.config_path.read_text(encoding="utf-8"))
            assert round(saved["groups"][0]["volume"]) == 37
            assert saved["groups"][0]["outputIds"] == [HEADPHONES]
        finally:
            sb.stop()
            shutil.rmtree(sb.dir, ignore_errors=True)


# -- what must not go wrong while a route changes (0.13.15.1) -----------------------


def sounds_again(api, name):
    """A test device counts on while it plays silence, so this listens."""
    return wait_for(lambda: loudest(record(api, name, 0.2)[0]) > LEVEL / 2, 15)


def test_an_output_that_cannot_be_reopened_comes_back(api):
    """A new latency opens the device again. When that failed, the output stayed in
    the list as if all was well, played nothing and was never tried again."""
    add_output(api, SPEAKERS)
    add_group(api, "Music", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    assert api.post("/api/test/device-open", json={"fail": 1}).status_code == 200
    r = api.post("/api/outputs/master", json={"name": SPEAKERS, "latencyMs": 60})
    assert r.status_code == 200, r.text
    assert sounds_again(api, SPEAKERS), "the output stays silent"
    out = find(state(api)["outputs"], name=SPEAKERS)
    assert (out["status"], out["latencyMs"], out["master"]) == ("active", 60, 100)


def test_an_output_reopened_right_after_its_device_was_lost_plays_again(api):
    """It was open again but never started: silent until another route changed."""
    add_output(api, SPEAKERS)
    add_group(api, "Music", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    for latency in (60, 0, 60):  # once the maintenance pass may come first and help
        assert api.post("/api/test/device-lost", json={"output": SPEAKERS}).status_code == 200
        lost = wait_for(
            lambda: find(state(api)["outputs"], name=SPEAKERS)["status"] == "offline", interval=0.01
        )
        assert lost, "the sound thread did not notice"
        r = api.post("/api/outputs/master", json={"name": SPEAKERS, "latencyMs": latency})
        assert r.status_code == 200, r.text
        assert sounds_again(api, SPEAKERS), "the output stays silent"


def test_an_output_unplugged_while_it_is_reopened_is_offline(api):
    add_output(api, SPEAKERS)
    add_group(api, "Music", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    device(api, SPEAKERS, connected=False)
    r = api.post("/api/outputs/master", json={"name": SPEAKERS, "latencyMs": 60})
    assert r.status_code == 200, r.text
    assert wait_for(lambda: find(state(api)["outputs"], name=SPEAKERS)["status"] == "offline", 10)
    device(api, SPEAKERS, connected=True)
    assert sounds_again(api, SPEAKERS), "it is back but plays nothing"


def test_a_bus_taken_off_an_output_lets_go_of_its_inputs(api):
    """The sound thread may still be mixing a bus that was just taken off. Its inputs
    were destroyed under it. Here every mix waits, so the change lands in the middle."""
    add_output(api, SPEAKERS)
    gid = add_group(api, "Music", [add_input(api, MIC)], [SPEAKERS])
    settle(api)
    assert api.post("/api/test/slow-mix", json={"ms": 100}).status_code == 200
    try:
        for _ in range(4):
            before = played(api, SPEAKERS)
            assert wait_for(lambda at=before: played(api, SPEAKERS) > at, 10)
            for outputs in ([], [SPEAKERS]):
                r = api.patch(f"/api/groups/{gid}", json={"outputIds": outputs})
                assert r.status_code == 200, r.text
    finally:
        api.post("/api/test/slow-mix", json={"ms": 0})
    logs = [e["message"] for e in api.get("/api/logs", params={"limit": 500}).json()["entries"]]
    assert not [m for m in logs if "still has inputs" in m]
