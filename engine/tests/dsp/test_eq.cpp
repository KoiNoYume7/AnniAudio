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

// EqChain, the engine's own EQ: each filter type, measured on what process()
// really does to a signal, not on the formula behind it.

#include "UnitTest.hpp"

#include "eq.hpp"

#include <cmath>
#include <vector>

using anniaudio::dsp::EqChain;
using anniaudio::dsp::FilterType;
using anniaudio::unit::near;

namespace {

constexpr double kRate = 48000.0;
constexpr double kPi = 3.14159265358979323846;

// Gain in dB at one frequency: a quiet sine in, its level out once settled.
// Quiet (-20 dB), so a boost never reaches the EQ's limit at full level.
double gainDb(EqChain& eq, double freq)
{
    const uint32_t frames = 48000;
    std::vector<float> buf(frames * 2);
    for (uint32_t i = 0; i < frames; ++i)
        buf[i * 2] = buf[i * 2 + 1] = static_cast<float>(0.1 * std::sin(2.0 * kPi * freq * i / kRate));
    eq.process(buf.data(), frames, 2);
    // How much of this very frequency is left, over the last half second.
    double re = 0, im = 0;
    for (uint32_t i = frames / 2; i < frames; ++i) {
        re += buf[i * 2] * std::cos(2.0 * kPi * freq * i / kRate);
        im += buf[i * 2] * std::sin(2.0 * kPi * freq * i / kRate);
    }
    return 20.0 * std::log10(std::hypot(re, im) / (frames / 4) / 0.1 + 1e-9);
}

double gainDb(FilterType type, double at, double gain, double q, double freq)
{
    EqChain eq;
    eq.addBand(type, at, gain, q);
    eq.prepare(kRate, 2);
    return gainDb(eq, freq);
}

} // namespace

TEST_CASE("eq: a 0 dB peak band leaves the signal unchanged")
{
    for (double f : { 50.0, 1000.0, 10000.0 })
        CHECK(near(gainDb(FilterType::Peak, 1000, 0, 1, f), 0.0, 0.01));
}

TEST_CASE("eq: a peak band changes its centre and leaves the rest")
{
    CHECK(near(gainDb(FilterType::Peak, 1000, 6, 1, 1000), 6.0, 0.1));
    CHECK(near(gainDb(FilterType::Peak, 1000, -12, 1, 1000), -12.0, 0.1));
    CHECK(near(gainDb(FilterType::Peak, 1000, 6, 1, 50), 0.0, 0.3));
    CHECK(near(gainDb(FilterType::Peak, 1000, 6, 1, 16000), 0.0, 0.3));
    CHECK(near(gainDb(FilterType::Peak, 1000, 6, 8, 500), 0.0, 0.3)); // a narrow one
}

TEST_CASE("eq: shelves change one side only")
{
    CHECK(near(gainDb(FilterType::LowShelf, 200, 6, 0.707, 20), 6.0, 0.3));
    CHECK(near(gainDb(FilterType::LowShelf, 200, -6, 0.707, 20), -6.0, 0.3));
    CHECK(near(gainDb(FilterType::LowShelf, 200, 6, 0.707, 8000), 0.0, 0.3));
    CHECK(near(gainDb(FilterType::HighShelf, 8000, 6, 0.707, 20000), 6.0, 0.5));
    CHECK(near(gainDb(FilterType::HighShelf, 8000, 6, 0.707, 200), 0.0, 0.3));
}

TEST_CASE("eq: low-pass and high-pass cut 3 dB at their frequency and the far side")
{
    CHECK(near(gainDb(FilterType::LowPass, 1000, 0, 0.707, 1000), -3.0, 0.1));
    CHECK(near(gainDb(FilterType::LowPass, 1000, 0, 0.707, 200), 0.0, 0.1));
    CHECK(gainDb(FilterType::LowPass, 1000, 0, 0.707, 10000) < -39.0);
    CHECK(near(gainDb(FilterType::HighPass, 1000, 0, 0.707, 1000), -3.0, 0.1));
    CHECK(near(gainDb(FilterType::HighPass, 1000, 0, 0.707, 10000), 0.0, 0.1));
    CHECK(gainDb(FilterType::HighPass, 1000, 0, 0.707, 100) < -39.0);
}

TEST_CASE("eq: a notch removes its frequency, an allpass none")
{
    CHECK(gainDb(FilterType::Notch, 1000, 0, 4, 1000) < -60.0);
    CHECK(near(gainDb(FilterType::Notch, 1000, 0, 4, 100), 0.0, 0.1));
    for (double f : { 100.0, 1000.0, 8000.0 })
        CHECK(near(gainDb(FilterType::Allpass, 1000, 0, 0.707, f), 0.0, 0.05));
}

TEST_CASE("eq: bands add up")
{
    EqChain eq;
    eq.addBand(FilterType::Peak, 1000, 6, 1);
    eq.addBand(FilterType::Peak, 1000, -2, 1);
    eq.prepare(kRate, 2);
    CHECK(near(gainDb(eq, 1000), 4.0, 0.1));
}

TEST_CASE("eq: left and right do not mix")
{
    EqChain eq;
    eq.addBand(FilterType::Peak, 1000, 6, 1);
    eq.prepare(kRate, 2);
    std::vector<float> buf(480 * 2, 0.0f);
    for (size_t i = 0; i < 480; ++i) buf[i * 2] = 0.1f; // left only
    eq.process(buf.data(), 480, 2);
    for (size_t i = 0; i < 480; ++i) CHECK(buf[i * 2 + 1] == 0.0f);
}
