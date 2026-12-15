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

// The mic path's end-to-end verdict, and the one-second peak hold behind it.

#include "UnitTest.hpp"

#include <string>
#include <thread>

#include "LevelProbe.hpp"
#include "audio_utils.hpp"

using namespace anniaudio::core;

TEST_CASE("mic signal: verdicts")
{
    CHECK(std::string(classifyMicSignal(false, 0.5f, 0.5f)) == "unknown");
    CHECK(std::string(classifyMicSignal(true, 0.0f, 0.0f)) == "quiet");
    CHECK(std::string(classifyMicSignal(true, 0.002f, 0.0f)) == "quiet");
    CHECK(std::string(classifyMicSignal(true, 0.3f, 0.3f)) == "ok");
    CHECK(std::string(classifyMicSignal(true, 0.3f, 0.19f)) == "ok"); // cable volume at 63 %
    CHECK(std::string(classifyMicSignal(true, 0.3f, 0.02f)) == "ok"); // -23 dB still counts
    CHECK(std::string(classifyMicSignal(true, 0.3f, 0.0f)) == "missing");
    CHECK(std::string(classifyMicSignal(true, 0.3f, 0.005f)) == "missing"); // -35 dB: not ours
}

TEST_CASE("peak hold keeps the loudest of the last second")
{
    PeakHold h;
    CHECK(h.get() == 0.0f);
    h.update(0.5f);
    h.update(0.1f);
    CHECK(h.get() == 0.5f); // a quieter packet does not lower it
    h.update(0.7f);
    CHECK(h.get() == 0.7f);
    h.reset();
    CHECK(h.get() == 0.0f);
}

TEST_CASE("peak hold lets go after the window")
{
    PeakHold h;
    h.update(0.8f);
    std::this_thread::sleep_for(std::chrono::milliseconds(1050));
    h.update(0.1f);
    CHECK(h.get() == 0.1f);
}
