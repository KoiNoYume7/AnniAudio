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

// Single-cable mode: which apps on the cable go to which group.

#include "UnitTest.hpp"

#include "single_cable.hpp"

using namespace anniaudio::core;

namespace {

const std::string kCable = "Line 1 (Virtual Audio Cable)";

ApplicationInfo session(uint32_t pid, const char* exe, const std::string& endpoint = kCable,
                        bool active = true)
{
    ApplicationInfo a;
    a.processId = pid;
    a.name = exe;
    a.endpoint = endpoint;
    a.isActive = active;
    return a;
}

AppRules rules()
{
    return parseAppRules(R"({"rules": [{"match": "spotify.exe", "group": "Music"},
                                        {"match": "*game*.exe", "group": "Game"},
                                        {"match": "chat.exe", "group": "Gone"}],
                             "ignore": ["Updater.exe"]})");
}

const std::vector<std::string> kGroups = { "Music", "Game", "System" };

} // namespace

TEST_CASE("single cable: globs match exe names, ignoring case")
{
    CHECK(globMatch("spotify.exe", "Spotify.EXE"));
    CHECK(globMatch("*game*.exe", "ReadyOrNotGame-Win64.exe"));
    CHECK(globMatch("app?.exe", "app1.exe"));
    CHECK(!globMatch("app?.exe", "app12.exe"));
    CHECK(!globMatch("spotify.exe", "spotify.exe.bak"));
    CHECK(globMatch("*", "anything.exe"));
}

TEST_CASE("single cable: app rules parse, malformed input gives none")
{
    const auto r = rules();
    CHECK(r.rules.size() == 3);
    CHECK(r.groupFor("SPOTIFY.exe").value_or("") == "Music");
    CHECK(!r.groupFor("discord.exe"));
    CHECK(r.ignored("updater.exe"));
    CHECK(parseAppRules("not json").rules.empty());
    CHECK(parseAppRules(R"({"rules": [{"match": ""}, 3], "ignore": [1]})").rules.empty());
    // Fields of another type: until 0.13.11 one of them ended the engine.
    const auto odd = parseAppRules(R"({"rules": [{"match": "a.exe", "group": null},
        {"match": 5, "group": "Game"}, {"match": "b.exe", "group": "Game"}]})");
    CHECK(odd.rules.size() == 1);
    CHECK(odd.groupFor("b.exe").value_or("") == "Game");
}

TEST_CASE("single cable: apps go to their rule's group, else the default group")
{
    const auto plan = planAssignments(
        { session(10, "Spotify.exe"), session(11, "discord.exe"), session(12, "megagame.exe") }, kCable, 1,
        {}, rules(), "System", kGroups);
    CHECK(plan.unassigned.empty());
    CHECK(plan.assign.size() == 3);
    CHECK(plan.assign[0].exe == "Spotify.exe" && plan.assign[0].group == "Music");
    CHECK(plan.assign[1].exe == "discord.exe" && plan.assign[1].group == "System");
    CHECK(plan.assign[2].group == "Game");
}

TEST_CASE("single cable: only active apps on the cable, not followed ones")
{
    const auto plan = planAssignments(
        {
            session(10, "spotify.exe", "Speakers"),     // another device
            session(11, "discord.exe", kCable, false),  // not playing
            session(12, "brave.exe"),                   // already followed
            session(1, "anniaudio-engine.exe"),         // the mixer itself
            session(16, "anniaudio-engine.exe"),        // another mixer (a test or mic path)
            session(17, "AnniAudio-Silent-Player.exe"), // a test helper
            session(13, "brave.exe"),
            session(14, "foo.exe"), // foo once, though twice
            session(15, "foo.exe"),
        },
        kCable, 1, { "brave.exe" }, rules(), "System", kGroups);
    CHECK(plan.assign.size() == 1);
    CHECK(plan.assign[0].exe == "foo.exe");
}

TEST_CASE("single cable: ignored apps and missing groups are reported")
{
    const auto plan =
        planAssignments({ session(10, "updater.exe"), session(11, "chat.exe"), session(12, "x.exe") }, kCable,
                        1, {}, rules(), "Nope", kGroups);
    CHECK(plan.assign.empty());
    CHECK(plan.unassigned.size() == 3);
    CHECK(plan.unassigned[0].reason == "ignored by the app rules");
    CHECK(plan.unassigned[1].reason == "group 'Gone' does not exist");
    CHECK(plan.unassigned[2].reason == "group 'Nope' does not exist");
}

TEST_CASE("single cable: group names match ignoring case")
{
    const auto plan = planAssignments({ session(10, "x.exe") }, kCable, 1, {}, {}, "system", kGroups);
    CHECK(plan.assign.size() == 1 && plan.assign[0].group == "System");
}
