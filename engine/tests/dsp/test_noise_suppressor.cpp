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

// NoiseSuppressor, the engine's wrapper around RNNoise: levels in -1..1 as the
// mixer uses them, stereo, and whole 10 ms blocks.

#include "UnitTest.hpp"

#include "noise_suppressor.hpp"

#include <cmath>
#include <cstdint>
#include <vector>

using anniaudio::dsp::NoiseSuppressor;

namespace {

constexpr uint32_t kBlock = 480; // 10 ms at 48 kHz
constexpr uint32_t kSeconds = 2;
constexpr uint32_t kFrames = 48000 * kSeconds;

// The same noise in every run, on every compiler.
std::vector<float> noise(size_t n, float level)
{
    std::vector<float> v(n);
    uint32_t s = 42;
    for (auto& x : v) {
        s = s * 1664525u + 1013904223u;
        x = (static_cast<float>(s >> 8) / 8388608.0f - 1.0f) * level;
    }
    return v;
}

// Level of one channel over the last second (RNNoise needs a moment to settle).
double rms(const std::vector<float>& stereo, uint32_t channel)
{
    double sum = 0;
    for (uint32_t i = kFrames - 48000; i < kFrames; ++i)
        sum += static_cast<double>(stereo[i * 2 + channel]) * stereo[i * 2 + channel];
    return std::sqrt(sum / 48000);
}

std::vector<float> denoised(std::vector<float> stereo)
{
    NoiseSuppressor ns;
    ns.prepare(2);
    for (uint32_t i = 0; i < kFrames; i += kBlock) ns.process(stereo.data() + i * 2, kBlock, 2);
    return stereo;
}

} // namespace

TEST_CASE("denoise: steady noise gets much quieter on both sides")
{
    const auto in = noise(kFrames * 2, 0.25f);
    const auto out = denoised(in);
    for (uint32_t c = 0; c < 2; ++c) {
        const double db = 20.0 * std::log10(rms(out, c) / rms(in, c) + 1e-9);
        std::printf("    channel %u: %.1f dB\n", c, db);
        CHECK(db < -15.0);
    }
    for (float x : out) REQUIRE(std::isfinite(x) && std::fabs(x) <= 1.0f);
}

TEST_CASE("denoise: silence stays silent, also next to a noisy side")
{
    auto in = noise(kFrames * 2, 0.25f);
    for (uint32_t i = 0; i < kFrames; ++i) in[i * 2 + 1] = 0.0f;
    CHECK(rms(denoised(in), 1) < 1e-4);
}

TEST_CASE("denoise: several blocks at once give the same as one by one")
{
    const auto in = noise(kFrames * 2, 0.25f);
    auto atOnce = in;
    NoiseSuppressor ns;
    ns.prepare(2);
    for (uint32_t i = 0; i < kFrames; i += kBlock * 4) ns.process(atOnce.data() + i * 2, kBlock * 4, 2);
    CHECK(atOnce == denoised(in));
}
