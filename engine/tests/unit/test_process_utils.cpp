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

// Finding an application's process to capture by executable name.

#include "UnitTest.hpp"

#include "process_utils.hpp"

using namespace anniaudio::core;

namespace {

// Process IDs that cannot exist (real ones are multiples of 4), so a creation
// time of 0 is never looked up on a real process.
ProcessEntry proc(uint32_t pid, uint32_t parent, const char* exe, uint64_t created)
{
    return ProcessEntry{ pid, parent, exe, created };
}

} // namespace

TEST_CASE("process: sources that are executable names, not process ids")
{
    CHECK(isExecutableName("spotify.exe"));
    CHECK(isExecutableName("Discord.exe"));
    CHECK(!isExecutableName("1234"));
    CHECK(!isExecutableName(""));
}

TEST_CASE("process: the app's root is captured, not its children")
{
    // explorer -> brave (root) -> brave (renderer, plays the audio)
    const std::vector<ProcessEntry> ps = {
        proc(101, 1, "explorer.exe", 10),
        proc(201, 101, "brave.exe", 20),
        proc(301, 201, "brave.exe", 30),
        proc(401, 201, "brave.exe", 31),
    };
    CHECK(findAppRoot(ps, "brave.exe") == 201);
    CHECK(findAppRoot(ps, "BRAVE.EXE") == 201);
    CHECK(findAppRoot(ps, "spotify.exe") == 0);
}

TEST_CASE("process: with the app started twice, the oldest root wins")
{
    const std::vector<ProcessEntry> ps = {
        proc(501, 1, "game.exe", 50),
        proc(601, 1, "game.exe", 40),
        proc(701, 601, "game.exe", 60),
    };
    CHECK(findAppRoot(ps, "game.exe") == 601);
}

TEST_CASE("process: an unknown start time sorts after known ones")
{
    const std::vector<ProcessEntry> ps = {
        proc(4294967281u, 1, "tool.exe", 0), // elevated: no creation time
        proc(801, 1, "tool.exe", 90),
    };
    CHECK(findAppRoot(ps, "tool.exe") == 801);
}

TEST_CASE("process: a parent cycle through reused pids still finds a process")
{
    const std::vector<ProcessEntry> ps = {
        proc(901, 905, "odd.exe", 1),
        proc(905, 901, "odd.exe", 2),
    };
    CHECK(findAppRoot(ps, "odd.exe") == 901);
}

TEST_CASE("process: executable of a pid")
{
    const std::vector<ProcessEntry> ps = { proc(101, 1, "explorer.exe", 10) };
    CHECK(exeOfPid(ps, 101) == "explorer.exe");
    CHECK(exeOfPid(ps, 999).empty());
}
