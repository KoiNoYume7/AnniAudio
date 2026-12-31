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

// MultiReaderRingBuffer (how a reader keeps up: test_drift_reader.cpp), and the
// choice of a short period.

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

TEST_CASE("ring: samples can be looked at, also across the end of the buffer")
{
    MultiReaderRingBuffer ring;
    ring.init(32);
    float next = 1.0f;
    writeRamp(ring, 100, next);
    CHECK(ring.head() == 100);
    CHECK(ring.capacity() == 32);

    std::vector<float> out(32, -1.0f);
    ring.peek(out.data(), out.size(), 68); // the oldest that is still there
    for (size_t i = 0; i < out.size(); ++i) CHECK(out[i] == static_cast<float>(69 + i));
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
