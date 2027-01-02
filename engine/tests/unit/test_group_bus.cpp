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

// The mixing path with fake capture devices: an InputProcessor that was never
// opened stands in for a microphone or an app, the test filling its ring at
// the real rate, and the GroupBus is driven the way an output's render
// callback drives it. Checks that what reaches an output is the inputs' sum
// at the group's level, silent when muted, and averaged into a mono output.

#include "UnitTest.hpp"

#include <cmath>
#include <vector>

#include "GroupBus.hpp"
#include "InputProcessor.hpp"

using namespace anniaudio::core;

namespace {

constexpr uint32_t kFrames = 480; // one 10 ms render period at 48 kHz

// A capture device playing a constant stereo level.
struct FakeSource {
    InputProcessor proc;
    float left;
    float right;

    FakeSource(float l, float r) : left(l), right(r)
    {
        proc.outputRing().init(static_cast<size_t>(InputProcessor::kProcessingRate) * 2 * 4);
    }
    void produce(uint32_t frames)
    {
        std::vector<float> buf(static_cast<size_t>(frames) * 2);
        for (uint32_t f = 0; f < frames; ++f) {
            buf[f * 2] = left;
            buf[f * 2 + 1] = right;
        }
        proc.outputRing().write(buf.data(), buf.size());
    }
};

// Plays `blocks` render periods with every source producing in step (the
// first ones fill the bus's wait); returns the last block.
std::vector<float> play(GroupBus& bus, const std::vector<FakeSource*>& sources, uint32_t channels,
                        int blocks = 100)
{
    std::vector<float> out(static_cast<size_t>(kFrames) * channels);
    for (int b = 0; b < blocks; ++b) {
        for (auto* s : sources) s->produce(kFrames);
        bus.mix(out.data(), kFrames, channels);
    }
    return out;
}

// Every frame of the block is (left, right), within 1 % (the drift
// correction resamples, which keeps a constant level but not to the bit).
bool level(const std::vector<float>& block, uint32_t channels, float left, float right)
{
    auto within = [](float got, float want) {
        return std::fabs(got - want) <= 0.01f * std::fabs(want) + 1e-5f;
    };
    for (size_t i = 0; i < block.size(); i += channels) {
        if (!within(block[i], left)) return false;
        if (channels == 2 && !within(block[i + 1], right)) return false;
    }
    return true;
}

} // namespace

TEST_CASE("group bus: an output hears the sum of the group's inputs at the group level")
{
    FakeSource mic(0.10f, 0.20f), game(0.05f, -0.10f);
    GroupBus bus;
    bus.addInput(mic.proc);
    bus.addInput(game.proc);
    bus.setGain(0.5f);
    CHECK(level(play(bus, { &mic, &game }, 2), 2, 0.075f, 0.05f));
    CHECK(bus.peak() > 0.07f);
}

TEST_CASE("group bus: muted is silence, unmuted plays again")
{
    FakeSource mic(0.3f, 0.3f);
    GroupBus bus;
    bus.addInput(mic.proc);
    CHECK(level(play(bus, { &mic }, 2), 2, 0.3f, 0.3f));
    bus.setMuted(true);
    CHECK(level(play(bus, { &mic }, 2, 5), 2, 0.0f, 0.0f));
    CHECK(bus.peak() == 0.0f);
    bus.setMuted(false);
    CHECK(level(play(bus, { &mic }, 2), 2, 0.3f, 0.3f));
}

TEST_CASE("group bus: a mono output gets the average of left and right")
{
    FakeSource src(0.2f, 0.4f);
    GroupBus bus;
    bus.addInput(src.proc);
    CHECK(level(play(bus, { &src }, 1), 1, 0.3f, 0.3f));
}

TEST_CASE("group bus: a removed input is no longer heard")
{
    FakeSource stays(0.1f, 0.1f), leaves(0.4f, 0.4f);
    GroupBus bus;
    bus.addInput(stays.proc);
    bus.addInput(leaves.proc);
    CHECK(level(play(bus, { &stays, &leaves }, 2), 2, 0.5f, 0.5f));
    bus.removeInput(leaves.proc);
    CHECK(level(play(bus, { &stays, &leaves }, 2), 2, 0.1f, 0.1f));
}

TEST_CASE("group bus: a dropped bus plays silence without its inputs")
{
    GroupBus bus;
    {
        FakeSource mic(0.3f, 0.3f), game(0.1f, 0.1f);
        bus.addInput(mic.proc);
        bus.addInput(game.proc);
        CHECK(level(play(bus, { &mic, &game }, 2), 2, 0.4f, 0.4f));
        bus.removeAllInputs();
        CHECK(bus.inputProcessors().empty());
    }
    CHECK(level(play(bus, {}, 2, 5), 2, 0.0f, 0.0f));
}
