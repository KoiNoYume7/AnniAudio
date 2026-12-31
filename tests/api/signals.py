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

"""What a test output played, compared with the tones that went in.

The test microphones play pure tones, so what arrives can be described by a few
numbers: how strong a tone is, and how much there is that is not the tone (a gap,
a click, noise, another source)."""

from __future__ import annotations

import array
import functools
import math
import time

RATE = 48000
SPEAKERS = "Test Speakers"
HEADPHONES = "Test Headphones"
CABLE = "Test Line (Virtual Audio Cable)"
MIC = "Test Mic"  # 440 Hz left, 660 Hz right, 48 kHz
VOICE = "Test Voice"  # 1000 Hz, mono, 44.1 kHz
LEVEL = 0.25  # how strong the microphones' tones are


def record(api, name: str, seconds: float) -> tuple[array.array, array.array]:
    """The next `seconds` this output plays: (left, right)."""
    want = int(seconds * RATE)
    start = played(api, name)
    deadline = time.monotonic() + 30 + 20 * seconds  # a busy machine plays slower
    while played(api, name) < start + want:
        assert time.monotonic() < deadline, f"{name} plays nothing"
        time.sleep(0.05)
    left, right = since(api, name, start)
    return left[:want], right[:want]


def since(api, name: str, start: int) -> tuple[array.array, array.array]:
    """All it has played since played() was `start`: (left, right)."""
    for _ in range(5):  # it plays on between the two requests
        frames = played(api, name) - start
        r = api.get("/api/test/recording", params={"name": name, "frames": frames + RATE // 4})
        r.raise_for_status()
        samples = array.array("f", r.content)
        first = int(r.headers["X-Frames-Played"]) - len(samples) // 2
        if first <= start:
            samples = samples[2 * (start - first) :]
            return samples[0::2], samples[1::2]
    raise AssertionError("the machine is too busy to read the recording")


def played(api, name: str) -> int:
    r = api.get("/api/test/recording", params={"name": name, "frames": 0})
    r.raise_for_status()
    return int(r.headers["X-Frames-Played"])


BLOCK = 480  # 10 ms


@functools.cache
def _model(freqs: tuple[float, ...]) -> tuple[list[list[float]], list[list[float]]]:
    """The waves a block is described with, and the matrix that finds their shares.
    Besides each tone, the tone times t: a pitch that is a hair off looks like that."""
    waves = []
    for f in freqs:
        w = 2 * math.pi * f / RATE
        for g in (math.sin, math.cos):
            wave = [g(w * i) for i in range(BLOCK)]
            waves += [wave, [v * (2 * i / BLOCK - 1) for i, v in enumerate(wave)]]
    size = len(waves)
    # The inverse of the waves' products, by Gauss-Jordan.
    m = [
        [math.sumprod(a, b) for b in waves] + [float(r == c) for c in range(size)]
        for r, a in enumerate(waves)
    ]
    for k in range(size):
        pivot = max(range(k, size), key=lambda r: abs(m[r][k]))
        m[k], m[pivot] = m[pivot], m[k]
        m[k] = [v / m[k][k] for v in m[k]]
        for r in range(size):
            if r != k:
                q = m[r][k]
                m[r] = [x - q * y for x, y in zip(m[r], m[k], strict=True)]
    return waves, [row[size:] for row in m]


def fit(samples, *freqs: float) -> tuple[list[float], float]:
    """(how strong each tone is on average, the most that is something else in any
    sample). Fitted to pieces of 10 ms: the mixer plays a source up to 0.2 % faster
    or slower to even out the devices' clocks (DriftReader), so over a longer
    time no fixed pitch fits. A gap or a click does not fit in any case."""
    waves, inverse = _model(freqs)
    levels = [0.0] * len(freqs)
    rest = 0.0
    count = len(samples) // BLOCK
    for b in range(count):
        block = samples[b * BLOCK : (b + 1) * BLOCK]
        products = [math.sumprod(w, block) for w in waves]
        share = [math.sumprod(row, products) for row in inverse]
        for i in range(len(freqs)):
            levels[i] += math.hypot(share[4 * i], share[4 * i + 2]) / count
        explained = [math.sumprod(share, column) for column in zip(*waves, strict=True)]
        rest = max(rest, max(abs(s - e) for s, e in zip(block, explained, strict=True)))
    return levels, rest


def loudest(samples) -> float:
    return max(map(abs, samples))
