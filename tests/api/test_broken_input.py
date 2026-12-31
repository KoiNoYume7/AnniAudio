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

"""Random broken input: requests and files made by chance from valid ones, with
parts missing, doubled, of the wrong type or far out of range (0.13.14). Whatever
comes, the engine refuses it or takes what it can: it never crashes, never answers
with a server error and never ends up in a state it could not have been set to.

The chance is fixed by a seed, so a failure can be repeated. ANNI_RANDOM_SEED=<n>
takes another one and ANNI_RANDOM_COUNT=<n> more tries (the night run does both).
"""

from __future__ import annotations

import copy
import json
import math
import os
import random

import httpx
import pytest
from helpers import wait_for
from signals import CABLE, HEADPHONES, MIC, SPEAKERS, VOICE

from anniaudio.sandbox import SandboxMixer

SEED = int(os.environ.get("ANNI_RANDOM_SEED", "1"))
COUNT = int(os.environ.get("ANNI_RANDOM_COUNT", "250"))

pytestmark = pytest.mark.slow

NASTY = [
    *(None, True, False, 0, -1, 1, 7, 1.5, -0.0, 1e9, -1e9, 1e38, 1e300, 5e-324),
    *(2**31, 2**32, 2**63, 2**64, -(2**63), 10**400),
    *("", " ", "0", "true", "zz", "\0", "\n", "ü€😀", "a" * 300, "x" * 70000, "%s%n%s", "../x"),
    *("..\\x", "C:x", "C:\\x", "\\\\x\\y", "CON", "a:b", "a/b", "*", "?"),
    *([], {}, [None], [[]], [1, "a"], {"a": 1}, {"name": {}}, [-1, 2**40], [{"id": -1}]),
]

INPUT = {
    "id": 1,
    "name": "Mic",
    "type": "device",
    "source": MIC,
    "denoise": False,
    "volume": 80.0,
    "muted": False,
    "eqPreset": "voice",
    "spatial": False,  # chance turns it on; loading its data takes over a second
    "azimuth": 30.0,
    "elevation": 0.0,
}
GROUP = {
    "id": 1,
    "name": "Main",
    "color": "#ff0000",
    "volume": 70.0,
    "muted": False,
    "inputIds": [1, 2],
    "outputIds": [SPEAKERS, HEADPHONES],
    "outputGains": {SPEAKERS: 50.0},
    "knobIndex": 2,
}
OUTPUT = {
    "name": SPEAKERS,
    "master": 90.0,
    "muted": False,
    "windowsVolume": False,
    "latencyMs": 40,
}
CONFIG = {
    "inputs": [INPUT, INPUT | {"id": 2, "name": "Voice", "source": VOICE}],
    "groups": [GROUP, GROUP | {"id": 2, "name": "Side", "inputIds": [2], "knobIndex": None}],
    "outputs": [OUTPUT, OUTPUT | {"name": HEADPHONES}],
    "singleCable": {"device": CABLE, "defaultGroup": "Main", "restoreDefault": SPEAKERS},
    "micPath": {"group": "Side", "output": CABLE, "capture": CABLE, "restoreDefault": MIC},
    "autoOutput": {"order": [HEADPHONES, SPEAKERS]},
}
SCENE = {
    "name": "S",
    "groups": [{k: GROUP[k] for k in ("name", "volume", "muted", "outputGains")}],
    "outputs": [{k: OUTPUT[k] for k in ("name", "master", "muted")}],
}
RULES = {
    "rules": [{"match": "spot*.exe", "group": "Main"}, {"match": "*", "group": "Side"}],
    "ignore": ["system.exe"],
}
# Never a key Windows knows: it would become a real hotkey on this PC.
HOTKEYS = {
    "hotkeys": [
        {"keys": "Ctrl+NoSuchKey", "action": "nudge_group_volume", "group": "Main", "delta": 5},
        {"keys": "NoSuchKey", "action": "set_input_direction", "input": "Mic", "delta": -90},
    ]
}

# Left out: shutdown and test/*, which end the engine when asked to; the app volume,
# which is Windows' own; a sound test that could really run (4 s).
REQUESTS = [
    ("POST", "/api/inputs", INPUT),
    ("PATCH", "/api/inputs/{n}", INPUT),
    ("POST", "/api/inputs/{n}/direction", {"azimuth": 10, "elevation": 5}),
    ("POST", "/api/inputs/{n}/level", {"peak": 0.5, "rms": 0.1}),
    ("DELETE", "/api/inputs/{n}", None),
    ("POST", "/api/groups", GROUP),
    ("PATCH", "/api/groups/{n}", GROUP),
    ("DELETE", "/api/groups/{n}", None),
    ("POST", "/api/outputs", {"name": SPEAKERS}),
    ("DELETE", "/api/outputs", {"name": HEADPHONES}),
    ("POST", "/api/outputs/master", OUTPUT | {"volume": 50}),
    ("POST", "/api/outputs/auto", {"device": HEADPHONES}),
    ("POST", "/api/outputs/sound-test", {"name": "zz", "input": "zz", "level": 1}),
    ("PUT", "/api/single-cable", CONFIG["singleCable"] | {"keepDefault": True}),
    ("PUT", "/api/mic-path", CONFIG["micPath"]),
    ("POST", "/api/scenes/save", {"name": "S"}),
    ("POST", "/api/scenes/apply", {"name": "S"}),
    ("POST", "/api/presets/save", {"path": "p"}),
    ("POST", "/api/presets/load", {"path": "p"}),
    ("POST", "/api/endpoints/default", {"name": SPEAKERS}),
]


def places(value, path=()):
    """Every place in a JSON value, as the way there."""
    yield path
    items = (
        value.items()
        if isinstance(value, dict)
        else enumerate(value)
        if isinstance(value, list)
        else ()
    )
    for k, v in items:
        yield from places(v, (*path, k))


def broken(rnd: random.Random, valid):
    """A copy with one to three things wrong."""
    value = copy.deepcopy(valid)
    for _ in range(rnd.randint(1, 3)):
        path = rnd.choice(list(places(value)))
        nasty = copy.deepcopy(rnd.choice(NASTY))
        if not path:
            if rnd.random() < 0.1:
                value = nasty
            continue
        parent = value
        for k in path[:-1]:
            parent = parent[k]
        k = path[-1]
        what = rnd.random()
        if what < 0.7:
            parent[k] = nasty
        elif what < 0.85:
            del parent[k]
        elif isinstance(parent, list):
            parent.append(copy.deepcopy(parent[k]))  # the same twice
        else:
            parent[str(nasty)[:50]] = copy.deepcopy(parent[k])
    return value


def without_real_keys(value):
    """Every "keys" gets a part Windows does not know: "0" alone would be a real
    hotkey, and take that key away from the user while the test runs."""
    if isinstance(value, dict):
        return {
            k: f"NoSuchKey+{v}" if k == "keys" and isinstance(v, str) else without_real_keys(v)
            for k, v in value.items()
        }
    return [without_real_keys(v) for v in value] if isinstance(value, list) else value


def as_text(rnd: random.Random, value) -> bytes:
    text = json.dumps(value, ensure_ascii=rnd.random() < 0.5).encode("utf-8", "surrogatepass")
    if rnd.random() < 0.1 and text:  # not JSON any more
        at = rnd.randrange(len(text))
        text = rnd.choice([text[:at], text[:at] + b"\xff" + text[at + 1 :], text + text[at:]])
    return text


def no_infinity(name: str):
    raise AssertionError(f"{name} in an answer is not JSON")


def sane_state(api: httpx.Client) -> dict:
    """The state, after checking that it could have been set through the API."""
    s = json.loads(api.get("/api/state").content, parse_constant=no_infinity)
    inputs = [i["id"] for i in s["inputs"]]
    outputs = [o["name"] for o in s["outputs"]]
    groups = [g["id"] for g in s["groups"]]
    for ids in (inputs, outputs, groups):
        assert len(set(ids)) == len(ids), "the same twice"
    assert 0 not in inputs + groups, "0 means no id"

    def level(what, value, most):
        assert math.isfinite(value) and 0 <= value <= most + 0.01, (what, value)

    for i in s["inputs"]:
        level(i["name"][:50], i["volume"], 200)
        assert -180 <= i["azimuth"] <= 180 and -90 <= i["elevation"] <= 90, i
    for g in s["groups"]:
        level(g["name"][:50], g["volume"], 200)
        assert set(g["inputIds"]) <= set(inputs), g
        for gain in g["outputGains"].values():
            level("send", gain, 200)
    for o in s["outputs"]:
        level(o["name"], o["master"], 200)
        assert 0 <= o["latencyMs"] <= 200
    return s


def shape(s: dict) -> list:
    """What must be the same after a restart."""
    return [
        sorted((i["id"], i["name"], i["source"], round(i["volume"], 1)) for i in s["inputs"]),
        sorted(
            (g["id"], g["name"], sorted(g["inputIds"]), sorted(g["outputIds"])) for g in s["groups"]
        ),
        sorted((o["name"], round(o["master"], 1), o["muted"]) for o in s["outputs"]),
        s["singleCable"]["device"],
    ]


@pytest.fixture
def engine():
    sb = SandboxMixer(test_devices=True, config=copy.deepcopy(CONFIG), keep_dir=True)
    try:
        yield sb.start()
    finally:
        sb.keep_dir = False
        sb.stop()


def strays(engine):
    """Files where the API has no business to write: "../x" would be one."""
    own = [engine.config_path.parent, engine.scenes_dir, engine.dir / "logs", engine.dir / "data"]
    return {
        p
        for p in engine.dir.rglob("*")
        if p.is_file() and not any(p.is_relative_to(folder) for folder in own)
    }


@pytest.mark.parametrize("part", range(4))
def test_random_requests(engine, part):
    rnd = random.Random(f"{SEED}/requests/{part}")
    before = strays(engine)
    with httpx.Client(base_url=engine.base_url, timeout=30) as api:
        for n in range(COUNT):
            method, path, valid = rnd.choice(REQUESTS)
            path = path.replace("{n}", str(rnd.choice([1, 2, 3, 0, 4294967295, 99999999999])))
            body = b"" if valid is None else as_text(rnd, broken(rnd, valid))
            told = (SEED, part, n, method, path, body[:300])
            try:
                r = api.request(method, path, content=body)
            except httpx.HTTPError as e:
                pytest.fail(f"{told}: {e!r}\n{engine.output()[-2000:]}")
            assert r.status_code < 500, (told, r.status_code, r.text[:300])
            if r.content:
                json.loads(r.content, parse_constant=no_infinity)
            if n % 10 == 9:
                try:
                    sane_state(api)
                except AssertionError as e:
                    raise AssertionError(f"within 10 requests before {told}: {e}") from e
        last = shape(sane_state(api))
        assert engine.stop(timeout=20) == 0
        engine.start(fresh=False)
        assert shape(sane_state(api)) == last, "a restart changed something"
        assert api.get("/api/health").json()["problems"] == [], "it saved what it cannot read"
    assert strays(engine) == before, "a name led out of the folder it belongs in"


@pytest.mark.parametrize("part", range(2))
def test_random_config_files(engine, part):
    """Read as presets: the same code as at the start, without 250 starts."""
    rnd = random.Random(f"{SEED}/files/{part}")
    presets = engine.config_path.parent
    engine.scenes_dir.mkdir(exist_ok=True)
    with httpx.Client(base_url=engine.base_url, timeout=60) as api:
        for n in range(COUNT // 2):  # each opens every device again
            config = as_text(rnd, broken(rnd, CONFIG))
            (presets / "random.json").write_bytes(config)
            r = api.post("/api/presets/load", json={"path": "random"})
            assert r.status_code < 500 or "failed to load" in r.text, (SEED, part, n, r.text)
            assert engine.alive(), (SEED, part, n, config)
            scene = as_text(rnd, broken(rnd, SCENE))
            (engine.scenes_dir / "S.json").write_bytes(scene)
            r = api.post("/api/scenes/apply", json={"name": "S"})
            assert r.status_code < 500 or "not valid JSON" in r.text, (SEED, part, n, scene, r.text)
            try:
                sane_state(api)
            except AssertionError as e:
                raise AssertionError(f"{(SEED, part, n)} {config!r} {scene!r}: {e}") from e


def test_random_app_rules_and_hotkeys(engine):
    rnd = random.Random(f"{SEED}/rules")
    rules = engine.dir / "config" / "app-rules.json"
    hotkeys = engine.dir / "config" / "hotkeys.json"
    with httpx.Client(base_url=engine.base_url, timeout=30) as api:
        for _ in range(5):
            hotkeys.write_bytes(as_text(rnd, without_real_keys(broken(rnd, HOTKEYS))))
            rules.write_bytes(as_text(rnd, broken(rnd, RULES)))
            engine.stop()
            engine.start(fresh=False)
            for _ in range(3):
                rules.write_bytes(as_text(rnd, broken(rnd, RULES)))
                assert api.get("/api/single-cable").status_code == 200
            sane_state(api)
        # Readable again: it goes on as if nothing had been.
        rules.write_text(json.dumps(RULES), encoding="utf-8")
        assert wait_for(lambda: api.get("/api/single-cable").status_code == 200)
