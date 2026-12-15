// AnniAudio - system-wide audio mixer for Windows 11
// Copyright (C) 2026 KoiNoYume7
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.
//
// SPDX-License-Identifier: GPL-3.0-or-later

// MultiReaderRingBuffer: the latency bound behind the sleep/resume fix.

#include "UnitTest.hpp"

#include "audio_utils.hpp"

#include <vector>

using anniaudio::core::MultiReaderRingBuffer;

namespace {

void writeRamp(MultiReaderRingBuffer& ring, size_t n, float& next)
{
    std::vector<float> buf(n);
    for (auto& v : buf) v = next++;
    ring.write(buf.data(), n);
}

} // namespace

TEST_CASE("ring: reader gets what was written, then silence")
{
    MultiReaderRingBuffer ring;
    ring.init(64);
    float next = 1.0f;
    size_t tail = ring.head();
    writeRamp(ring, 10, next);

    std::vector<float> out(16, -1.0f);
    CHECK(ring.readOrSilence(out.data(), 16, tail) == 10);
    CHECK(out[0] == 1.0f);
    CHECK(out[9] == 10.0f);
    CHECK(out[10] == 0.0f);
    CHECK(tail == ring.head());
}

TEST_CASE("ring: a lapped reader skips the overwritten samples")
{
    MultiReaderRingBuffer ring;
    ring.init(32);
    float next = 1.0f;
    size_t tail = ring.head();
    writeRamp(ring, 100, next);

    std::vector<float> out(8);
    ring.readOrSilence(out.data(), 8, tail);
    CHECK(out[0] == 69.0f); // oldest sample still in the buffer: 100 - 32 + 1
}

TEST_CASE("ring: a reader within the bound keeps all samples")
{
    MultiReaderRingBuffer ring;
    ring.init(10000);
    float next = 1.0f;
    size_t tail = ring.head();
    writeRamp(ring, 500, next);

    std::vector<float> out(100);
    bool resynced = true;
    ring.readBounded(out.data(), 100, tail, 1000, 200, resynced);
    CHECK(!resynced);
    CHECK(out[0] == 1.0f);
}

TEST_CASE("ring: a reader far behind (sleep/resume) catches up to keepLag")
{
    MultiReaderRingBuffer ring;
    ring.init(48000 * 2 * 4); // 4 s, like an input's output ring
    float next = 1.0f;
    size_t tail = ring.head();
    writeRamp(ring, 96000, next); // one second piled up while the output was stalled

    std::vector<float> out(960);
    bool resynced = false;
    ring.readBounded(out.data(), 960, tail, 960 + 9600, 960 + 1920, resynced);
    CHECK(resynced);
    // After the jump only keepLag samples were waiting; 960 of them were read.
    CHECK(ring.available(tail) == 1920);
    CHECK(out[0] == static_cast<float>(96000 - (960 + 1920) + 1));
}

TEST_CASE("ring: slow drift is corrected once, then stays bounded")
{
    MultiReaderRingBuffer ring;
    ring.init(48000 * 2 * 4);
    float next = 1.0f;
    size_t tail = ring.head();
    std::vector<float> out(960);
    int resyncs = 0;
    // The producer writes 2% more than the consumer reads, for 20 s of audio.
    for (int period = 0; period < 2000; ++period) {
        writeRamp(ring, 980, next);
        bool resynced = false;
        ring.readBounded(out.data(), 960, tail, 960 + 9600, 960 + 1920, resynced);
        if (resynced) ++resyncs;
        CHECK(ring.available(tail) <= 9600 + 980);
    }
    CHECK(resyncs >= 1);
    CHECK(resyncs < 10);
}

TEST_CASE("short period: about 3 ms within what the device offers")
{
    using anniaudio::core::chooseShortPeriod;
    // Values real devices report (default, fundamental, min, max).
    CHECK(chooseShortPeriod(480, 1, 48, 480) == 144);    // a virtual cable
    CHECK(chooseShortPeriod(480, 4, 96, 480) == 144);    // a laptop mic array
    CHECK(chooseShortPeriod(480, 480, 480, 480) == 0);   // only the default (HDMI, Bluetooth, Realtek)
    CHECK(chooseShortPeriod(480, 128, 128, 480) == 256); // rounded up to the step
    CHECK(chooseShortPeriod(480, 160, 160, 480) == 160);
    CHECK(chooseShortPeriod(480, 32, 192, 480) == 192); // its minimum is above 3 ms
    CHECK(chooseShortPeriod(441, 7, 21, 441) == 147);   // 44.1 kHz steps
    CHECK(chooseShortPeriod(480, 0, 96, 480) == 0);     // nonsense values
    CHECK(chooseShortPeriod(480, 4, 0, 480) == 0);
    CHECK(chooseShortPeriod(480, 200, 200, 400) == 200);
    CHECK(chooseShortPeriod(480, 300, 300, 400) == 300); // the step cannot fit 144: its minimum
}
