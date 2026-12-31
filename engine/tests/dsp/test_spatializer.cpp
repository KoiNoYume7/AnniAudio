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

// Spatializer, the engine's 3D audio, with the bundled head data (MIT KEMAR):
// the convolution is exact and the direction is where it should be. Whether it
// sounds good is for ears: engine/tests/poc_hrtf.cpp renders a file to listen to.

#include "UnitTest.hpp"

#include "spatializer.hpp"

#include <mysofa.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <thread>
#include <vector>

using anniaudio::dsp::Spatializer;

namespace {

constexpr double kRate = 48000.0;
constexpr uint32_t kMaxBlock = 512;

struct Ears {
    std::vector<float> left, right;
};

// What reaches each ear for a mono signal, given to the engine in blocks.
Ears render(Spatializer& sp, const std::vector<float>& mono, uint32_t block)
{
    Ears out;
    std::vector<float> stereo(block * 2);
    sp.reset();
    for (size_t i = 0; i < mono.size(); i += block) {
        const auto n = static_cast<uint32_t>(std::min<size_t>(block, mono.size() - i));
        sp.process(mono.data() + i, stereo.data(), n);
        for (uint32_t f = 0; f < n; ++f) {
            out.left.push_back(stereo[f * 2]);
            out.right.push_back(stereo[f * 2 + 1]);
        }
    }
    return out;
}

// A single click, and what the ears hear of it.
Ears click(Spatializer& sp, float azimuth)
{
    sp.setDirection(azimuth, 0.0f);
    std::vector<float> mono(sp.irLength() + 128, 0.0f);
    mono[0] = 1.0f;
    return render(sp, mono, 256);
}

double level(const std::vector<float>& v)
{
    double s = 0;
    for (float x : v) s += static_cast<double>(x) * x;
    return std::sqrt(s / static_cast<double>(v.size()));
}

// When the click arrives: the first sample above 15 % of its peak.
int arrival(const std::vector<float>& v)
{
    float peak = 0;
    for (float x : v) peak = std::max(peak, std::fabs(x));
    for (size_t i = 0; i < v.size(); ++i)
        if (std::fabs(v[i]) >= peak * 0.15f) return static_cast<int>(i);
    return -1;
}

double largestDifference(const std::vector<float>& a, const std::vector<float>& b)
{
    double d = a.size() == b.size() ? 0.0 : 1e9;
    for (size_t i = 0; i < std::min(a.size(), b.size()); ++i)
        d = std::max(d, static_cast<double>(std::fabs(a[i] - b[i])));
    return d;
}

} // namespace

TEST_CASE("3d: the block size does not change the sound")
{
    Spatializer sp;
    REQUIRE(sp.loadHrtf(ANNI_HRTF_FILE, kRate, kMaxBlock));
    std::vector<float> mono(4000);
    uint32_t s = 12345;
    for (auto& x : mono) {
        s = s * 1664525u + 1013904223u;
        x = static_cast<float>(s >> 8) / 8388608.0f - 1.0f;
    }
    sp.setDirection(30.0f, 0.0f);
    const auto whole = render(sp, mono, 512);
    for (uint32_t block : { 100u, 337u }) {
        const auto parts = render(sp, mono, block);
        CHECK(largestDifference(whole.left, parts.left) < 1e-4);
        CHECK(largestDifference(whole.right, parts.right) < 1e-4);
    }
}

TEST_CASE("3d: a click comes out as the measured response of that direction")
{
    Spatializer sp;
    REQUIRE(sp.loadHrtf(ANNI_HRTF_FILE, kRate, kMaxBlock));
    const auto heard = click(sp, 40.0f);

    int length = 0, err = 0;
    MYSOFA_EASY* data = mysofa_open(ANNI_HRTF_FILE, static_cast<float>(kRate), &length, &err);
    REQUIRE(data && length == static_cast<int>(sp.irLength()));
    std::vector<float> left(length), right(length);
    float delayL = 0, delayR = 0;
    float at[3] = { 40.0f, 0.0f, 1.0f };
    mysofa_s2c(at);
    mysofa_getfilter_float(data, at[0], at[1], at[2], left.data(), right.data(), &delayL, &delayR);
    mysofa_close(data);

    auto difference = [&](const std::vector<float>& out, const std::vector<float>& ir, float delay) {
        const auto offset = static_cast<size_t>(std::max(0L, std::lround(delay)));
        double d = 0;
        for (size_t i = 0; i < ir.size() && offset + i < out.size(); ++i)
            d = std::max(d, static_cast<double>(std::fabs(out[offset + i] - ir[i])));
        return d;
    };
    CHECK(difference(heard.left, left, delayL) < 1e-3);
    CHECK(difference(heard.right, right, delayR) < 1e-3);
}

TEST_CASE("3d: the near ear hears it louder and first")
{
    Spatializer sp;
    REQUIRE(sp.loadHrtf(ANNI_HRTF_FILE, kRate, kMaxBlock));
    auto louderLeft = [](const Ears& e) { return 20.0 * std::log10(level(e.left) / level(e.right)); };

    const auto fromLeft = click(sp, 90.0f); // +90 is left
    CHECK(louderLeft(fromLeft) > 3.0);
    CHECK(arrival(fromLeft.left) < arrival(fromLeft.right));

    const auto fromRight = click(sp, -90.0f);
    CHECK(louderLeft(fromRight) < -3.0);
    CHECK(arrival(fromRight.right) < arrival(fromRight.left));

    CHECK(std::fabs(louderLeft(click(sp, 0.0f))) < 3.0);
}

TEST_CASE("3d: the file is read once for everyone")
{
    // Reading it takes most of a second: until 0.13.14 every input did so twice.
    const auto start = std::chrono::steady_clock::now();
    std::vector<Spatializer> many(30);
    for (auto& sp : many) REQUIRE(sp.loadHrtf(ANNI_HRTF_FILE, kRate, kMaxBlock));
    const std::chrono::duration<double> took = std::chrono::steady_clock::now() - start;
    CHECK(took.count() < 6.0);

    Spatializer none;
    CHECK(!none.loadHrtf("no such file.sofa", kRate, kMaxBlock));
    CHECK(!none.loadHrtf("no such file.sofa", kRate, kMaxBlock));
}

TEST_CASE("3d: two inputs that turn at the same time do not disturb each other")
{
    Spatializer a, b;
    REQUIRE(a.loadHrtf(ANNI_HRTF_FILE, kRate, kMaxBlock));
    REQUIRE(b.loadHrtf(ANNI_HRTF_FILE, kRate, kMaxBlock));
    // Between two measured directions: only there is the response worked out.
    const auto want = click(a, 92.3f);
    std::atomic<bool> done{ false };
    std::thread other([&] {
        while (!done) b.setDirection(-41.7f, 3.0f);
    });
    double worst = 0;
    for (int i = 0; i < 3000; ++i) {
        const auto got = click(a, 92.3f);
        worst = std::max(
            { worst, largestDifference(got.left, want.left), largestDifference(got.right, want.right) });
    }
    done = true;
    other.join();
    CHECK(worst < 1e-6);
}
