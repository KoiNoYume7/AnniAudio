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

// Small audio helpers: which device failures are normal (logged at info).

#include "UnitTest.hpp"

#include "audio_utils.hpp"

using namespace anniaudio::core;

TEST_CASE("audio utils: an unplugged device or a restarting audio service went away")
{
    CHECK(deviceWentAway(AUDCLNT_E_DEVICE_INVALIDATED));
    CHECK(deviceWentAway(AUDCLNT_E_SERVICE_NOT_RUNNING));
}

TEST_CASE("audio utils: other failures are errors")
{
    CHECK(!deviceWentAway(E_FAIL));
    CHECK(!deviceWentAway(AUDCLNT_E_BUFFER_ERROR));
    CHECK(!deviceWentAway(E_OUTOFMEMORY));
}

TEST_CASE("audio utils: a buffer size that cannot be true is not believed")
{
    CHECK(checkedBufferFrames(S_OK, 9600, 48000) == 9600);
    CHECK(checkedBufferFrames(S_OK, 88200, 44100) == 88200);
    CHECK(checkedBufferFrames(S_OK, 0xBEBEBEBE, 48000) == 480); // memory nobody has written
    CHECK(checkedBufferFrames(S_OK, 0, 48000) == 480);
    CHECK(checkedBufferFrames(E_FAIL, 9600, 44100) == 441);
}

namespace {

// A 1 kHz tone at 44.1 kHz, converted to 48 kHz in packets of these sizes (used
// again and again).
std::vector<float> converted(const std::vector<uint32_t>& packets, uint32_t channels)
{
    constexpr uint32_t kFrames = 8820;
    std::vector<float> src(static_cast<size_t>(kFrames) * channels);
    for (uint32_t f = 0; f < kFrames; ++f)
        for (uint32_t c = 0; c < channels; ++c)
            src[static_cast<size_t>(f) * channels + c] =
                static_cast<float>(std::sin(2.0 * 3.14159265358979 * 1000.0 * f / 44100.0) / (c + 1.0));
    std::vector<float> out;
    std::vector<float> part(static_cast<size_t>(kFrames) * 2 * channels);
    ConvertState state;
    uint32_t at = 0;
    for (size_t i = 0; at < kFrames; ++i) {
        const uint32_t n = std::min(packets[i % packets.size()], kFrames - at);
        const uint32_t got = convertBuffer(src.data() + static_cast<size_t>(at) * channels, n, channels,
                                           part.data(), kFrames * 2, channels, 48000.0 / 44100.0, state);
        out.insert(out.end(), part.begin(), part.begin() + static_cast<ptrdiff_t>(got) * channels);
        at += n;
    }
    return out;
}

} // namespace

TEST_CASE("audio utils: a stream sounds the same however it is cut into packets")
{
    for (const uint32_t channels : { 1u, 2u }) {
        const auto whole = converted({ 8820 }, channels);
        CHECK(whole.size() / channels > 9590 && whole.size() / channels <= 9601);
        for (const auto& packets : std::vector<std::vector<uint32_t>>{ { 441 }, { 1 }, { 448, 7, 1, 300 } }) {
            const auto cut = converted(packets, channels);
            CHECK(cut.size() == whole.size());
            float worst = 0.0f;
            for (size_t i = 0; i < std::min(cut.size(), whole.size()); ++i)
                worst = std::max(worst, std::fabs(cut[i] - whole[i]));
            CHECK(worst < 1e-4f);
        }
    }
}

TEST_CASE("audio utils: without a change of rate every sample stays as it is")
{
    const std::vector<float> src{ 0.1f, 0.2f, 0.3f, 0.4f, 0.5f, 0.6f };
    std::vector<float> out(6);
    ConvertState state;
    CHECK(convertBuffer(src.data(), 3, 2, out.data(), 3, 2, 1.0, state) == 3);
    CHECK(out == src);
    // Mono into stereo: the second channel is silent.
    CHECK(convertBuffer(src.data(), 3, 1, out.data(), 3, 2, 1.0, state) == 3);
    CHECK(out == std::vector<float>({ 0.1f, 0.0f, 0.2f, 0.0f, 0.3f, 0.0f }));
}

TEST_CASE("audio utils: a device's whole name wins over a part of another's")
{
    const std::vector<std::string> names{ "Back Speakers (X)", "Speakers (X)", "Line 1" };
    CHECK(bestNameMatch(names, "Speakers (X)") == 1u);
    CHECK(bestNameMatch(names, "speakers (x)") == 1u);
    CHECK(bestNameMatch(names, "Speakers") == 0u); // only parts match: the first
    CHECK(bestNameMatch(names, "line") == 2u);
    CHECK(!bestNameMatch(names, "Headphones"));
    CHECK(!bestNameMatch({}, "Line 1"));
}
