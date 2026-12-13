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

// EqChain: a flat band is transparent; a cut attenuates its frequency.

#include "UnitTest.hpp"

#include "eq.hpp"

#include <cmath>
#include <vector>

using anniaudio::dsp::EqChain;

namespace {

double rmsOfSine(EqChain& eq, double freq, double rate)
{
    const uint32_t frames = 48000;
    std::vector<float> buf(frames * 2);
    for (uint32_t i = 0; i < frames; ++i) {
        float v = static_cast<float>(std::sin(2.0 * 3.14159265358979 * freq * i / rate));
        buf[i * 2] = buf[i * 2 + 1] = v;
    }
    eq.process(buf.data(), frames, 2);
    double sum = 0;
    for (uint32_t i = frames / 2; i < frames; ++i) sum += static_cast<double>(buf[i * 2]) * buf[i * 2];
    return std::sqrt(sum / (frames / 2));
}

} // namespace

TEST_CASE("eq: a 0 dB peak band leaves the signal unchanged")
{
    EqChain eq;
    eq.addBand(anniaudio::dsp::FilterType::Peak, 1000.0, 0.0, 1.0);
    eq.prepare(48000.0, 2);
    CHECK(anniaudio::unit::near(rmsOfSine(eq, 1000.0, 48000.0), 1.0 / std::sqrt(2.0), 0.01));
}

TEST_CASE("eq: a -12 dB peak band attenuates its centre frequency")
{
    EqChain eq;
    eq.addBand(anniaudio::dsp::FilterType::Peak, 1000.0, -12.0, 1.0);
    eq.prepare(48000.0, 2);
    const double gainDb = 20.0 * std::log10(rmsOfSine(eq, 1000.0, 48000.0) * std::sqrt(2.0));
    CHECK(anniaudio::unit::near(gainDb, -12.0, 0.5));
}
