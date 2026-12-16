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

"""Draws the AnniAudio icon (assets/anniaudio.ico): three mixer faders on a
blue rounded square. Pure Python, so it needs nothing installed.

    python tools/make_icon.py          # writes assets/anniaudio.ico
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIZES = (16, 20, 24, 32, 40, 48, 64, 256)
SS = 8  # supersampling per axis

TOP = (0x4F, 0x8D, 0xF7)  # gradient, top-left
BOTTOM = (0x6D, 0x4A, 0xE8)  # gradient, bottom-right
TRACK = (255, 255, 255, 110)
KNOB = (255, 255, 255, 255)


def coverage(size: int, inside) -> list[list[float]]:
    """Fraction of each pixel inside the shape (x, y in 0..1 units)."""
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            hits = 0
            for sy in range(SS):
                for sx in range(SS):
                    if inside((px + (sx + 0.5) / SS) / size, (py + (sy + 0.5) / SS) / size):
                        hits += 1
            row.append(hits / (SS * SS))
        rows.append(row)
    return rows


def rounded_rect(x0: float, y0: float, x1: float, y1: float, r: float):
    def inside(x: float, y: float) -> bool:
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return False
        cx = min(max(x, x0 + r), x1 - r)
        cy = min(max(y, y0 + r), y1 - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r

    return inside


def blend(dst: tuple[float, float, float, float], rgb, alpha: float):
    r, g, b, a = dst
    out_a = alpha + a * (1 - alpha)
    if out_a == 0:
        return (0.0, 0.0, 0.0, 0.0)
    mix = [(c * alpha + d * a * (1 - alpha)) / out_a for c, d in zip(rgb, (r, g, b), strict=True)]
    return (mix[0], mix[1], mix[2], out_a)


def draw(size: int) -> bytes:
    pixels = [[(0.0, 0.0, 0.0, 0.0)] * size for _ in range(size)]
    margin = 0.06 if size >= 32 else 0.02
    bg = coverage(size, rounded_rect(margin, margin, 1 - margin, 1 - margin, 0.22))
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size)
            rgb = tuple(a + (b - a) * t for a, b in zip(TOP, BOTTOM, strict=True))
            pixels[y][x] = blend(pixels[y][x], rgb, bg[y][x])
    # Three faders: thin tracks, knobs at different heights.
    track_w = max(0.06, 1.6 / size)
    knob_w, knob_h = max(0.17, 3.2 / size), max(0.09, 2.4 / size)
    for cx, level in ((0.30, 0.38), (0.50, 0.62), (0.70, 0.30)):
        track = rounded_rect(cx - track_w / 2, 0.22, cx + track_w / 2, 0.78, track_w / 2)
        cov = coverage(size, track)
        for y in range(size):
            for x in range(size):
                if cov[y][x]:
                    pixels[y][x] = blend(pixels[y][x], TRACK[:3], cov[y][x] * TRACK[3] / 255)
        ky = 0.22 + level * 0.56
        knob = rounded_rect(
            cx - knob_w / 2, ky - knob_h / 2, cx + knob_w / 2, ky + knob_h / 2, knob_h / 2.2
        )
        cov = coverage(size, knob)
        for y in range(size):
            for x in range(size):
                if cov[y][x]:
                    pixels[y][x] = blend(pixels[y][x], KNOB[:3], cov[y][x])
    raw = b"".join(
        b"\0" + b"".join(bytes(round(c) for c in p[:3]) + bytes([round(p[3] * 255)]) for p in row)
        for row in pixels
    )
    return png(size, raw)


def png(size: int, raw: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def ico(images: dict[int, bytes]) -> bytes:
    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    body = b""
    for size, data in images.items():
        dim = 0 if size >= 256 else size
        out += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return out + body


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    images = {s: draw(s) for s in SIZES}
    (root / "assets" / "anniaudio.ico").write_bytes(ico(images))
    (root / "assets" / "anniaudio-256.png").write_bytes(images[256])
    print("wrote assets/anniaudio.ico and assets/anniaudio-256.png")


if __name__ == "__main__":
    main()
