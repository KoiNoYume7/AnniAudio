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

#include "UnitTest.hpp"

#include <cmath>
#include <cstdint>
#include <vector>

#include "sweep_finder.hpp"

using anniaudio::dsp::makeSweep;
using anniaudio::dsp::SweepFinder;

namespace {

constexpr uint32_t kRate = 48000;

struct Noise {
    uint32_t state = 12345;
    float next() // uniform in [-1, 1)
    {
        state = state * 1664525u + 1013904223u;
        return static_cast<float>(state >> 8) / 8388608.0f - 1.0f;
    }
};

// A recording of `seconds` with uniform noise of the given peak level.
std::vector<float> noiseBed(double seconds, float level, uint32_t seed = 12345)
{
    Noise n{ seed };
    std::vector<float> rec(static_cast<size_t>(seconds * kRate));
    for (float& s : rec) s = level * n.next();
    return rec;
}

void addAt(std::vector<float>& rec, const std::vector<float>& sig, size_t at, float gain)
{
    for (size_t i = 0; i < sig.size() && at + i < rec.size(); ++i) rec[at + i] += gain * sig[i];
}

SweepFinder::Hit findIn(const std::vector<float>& rec, size_t from = 0, size_t to = SIZE_MAX)
{
    SweepFinder f(makeSweep(kRate));
    f.analyse(rec.data(), rec.size());
    return f.find(from, to);
}

} // namespace

TEST_CASE("sweep finder: finds a clean sweep to the sample")
{
    auto rec = noiseBed(2.0, 0.0f);
    addAt(rec, makeSweep(kRate), 31234, 0.5f);
    const auto hit = findIn(rec);
    REQUIRE(hit.found);
    CHECK(std::fabs(hit.at - 31234.0) < 0.5);
}

TEST_CASE("sweep finder: hears a quiet sweep under noise")
{
    // The sweep at a quarter of the noise's peak level (about -10 dB SNR).
    auto rec = noiseBed(3.0, 0.08f);
    addAt(rec, makeSweep(kRate), 70000, 0.02f);
    const auto hit = findIn(rec);
    REQUIRE(hit.found);
    CHECK(std::fabs(hit.at - 70000.0) < 1.0);
}

TEST_CASE("sweep finder: picks the direct sound over a louder echo")
{
    auto rec = noiseBed(2.0, 0.005f);
    const auto sweep = makeSweep(kRate);
    addAt(rec, sweep, 40000, 0.5f);        // direct
    addAt(rec, sweep, 40000 + 144, 0.9f);  // 3 ms later, louder (a reflection near the mic)
    addAt(rec, sweep, 40000 + 1200, 0.3f); // 25 ms later
    const auto hit = findIn(rec);
    REQUIRE(hit.found);
    CHECK(std::fabs(hit.at - 40000.0) < 1.0);
}

TEST_CASE("sweep finder: a speaker's phase response does not shift the result")
{
    // A small speaker: a high-pass around 800 Hz and a low-pass around 5 kHz,
    // both first order (they turn the phase by up to 90 degrees each).
    auto sweep = makeSweep(kRate);
    const double dt = 1.0 / kRate;
    const double rcH = 1.0 / (2.0 * 3.14159265 * 800.0);
    const double rcL = 1.0 / (2.0 * 3.14159265 * 5000.0);
    const double aH = rcH / (rcH + dt);
    const double aL = dt / (rcL + dt);
    double prevIn = 0.0, hp = 0.0, lp = 0.0;
    std::vector<float> played(sweep.size() + 480, 0.0f);
    for (size_t i = 0; i < played.size(); ++i) {
        const double in = i < sweep.size() ? sweep[i] : 0.0;
        hp = aH * (hp + in - prevIn);
        prevIn = in;
        lp += aL * (hp - lp);
        played[i] = static_cast<float>(lp);
    }
    auto rec = noiseBed(2.0, 0.002f);
    addAt(rec, played, 50000, 1.0f);
    const auto hit = findIn(rec);
    REQUIRE(hit.found);
    CHECK(std::fabs(hit.at - 50000.0) < 3.0); // 0.06 ms
}

TEST_CASE("sweep finder: noise alone is not a sweep")
{
    const auto rec = noiseBed(2.0, 0.1f, 777);
    CHECK(!findIn(rec).found);
    std::vector<float> silent(96000, 0.0f);
    CHECK(!findIn(silent).found);
}

TEST_CASE("sweep finder: windows separate repeated sweeps")
{
    auto rec = noiseBed(3.0, 0.01f);
    const auto sweep = makeSweep(kRate);
    for (size_t k = 0; k < 3; ++k) addAt(rec, sweep, 20000 + k * 38400 + 9000, 0.3f);
    SweepFinder f(makeSweep(kRate));
    f.analyse(rec.data(), rec.size());
    for (size_t k = 0; k < 3; ++k) {
        const auto hit = f.find(20000 + k * 38400, rec.size());
        REQUIRE(hit.found);
        CHECK(std::fabs(hit.at - static_cast<double>(20000 + k * 38400 + 9000)) < 1.0);
    }
}
