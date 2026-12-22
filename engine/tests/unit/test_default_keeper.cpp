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

// Single-cable mode keeping the cable the Windows default output: when it
// takes it back, when it waits, and when it stops and only reports. Pure
// logic: no default is changed here.

#include "UnitTest.hpp"

#include "default_keeper.hpp"

using namespace anniaudio::core;
using namespace std::chrono_literals;

namespace {

using Clock = DefaultKeeper::Clock;

KeeperView cableIsDefault()
{
    KeeperView v;
    v.enabled = true;
    v.present = true;
    v.isDefault = true;
    v.cableId = "cable";
    v.currentDefault = "Line 1";
    return v;
}

KeeperView movedTo(const char* device)
{
    KeeperView v = cableIsDefault();
    v.isDefault = false;
    v.currentDefault = device;
    return v;
}

} // namespace

TEST_CASE("default keeper: a default that moved away from the cable is taken back")
{
    DefaultKeeper k;
    const auto t0 = Clock::now();
    CHECK(!k.decide(cableIsDefault(), t0).takeBack);
    CHECK(k.state() == KeeperState::Keeping);
    const auto act = k.decide(movedTo("Headphones (Buds)"), t0 + 2s);
    CHECK(act.takeBack);
    CHECK(act.cableId == "cable");
    CHECK(act.from == "Headphones (Buds)");
    k.tookBack(true, act.from, "", t0 + 2s);
    CHECK(k.count() == 1u);
    CHECK(k.lastFrom() == "Headphones (Buds)");
    CHECK(k.state() == KeeperState::Keeping);
}

TEST_CASE("default keeper: a cable that never was the default is left alone")
{
    // The user declined making it the default: only reported, never forced.
    DefaultKeeper k;
    CHECK(!k.decide(movedTo("Speakers"), Clock::now()).takeBack);
    CHECK(k.state() == KeeperState::Waiting);
}

TEST_CASE("default keeper: moving away again right after a take-back stops it")
{
    DefaultKeeper k;
    const auto t0 = Clock::now();
    k.decide(cableIsDefault(), t0);
    auto act = k.decide(movedTo("Speakers"), t0 + 2s);
    CHECK(act.takeBack);
    k.tookBack(true, act.from, "", t0 + 2s);
    k.decide(cableIsDefault(), t0 + 4s);
    CHECK(!k.decide(movedTo("Speakers"), t0 + 10s).takeBack); // within the fight window
    CHECK(k.state() == KeeperState::GaveUp);
    CHECK(!k.problem("Line 1").empty());
    CHECK(!k.decide(movedTo("Speakers"), t0 + 10min).takeBack); // stays given up
}

TEST_CASE("default keeper: after giving up, the cable made default again is kept again")
{
    DefaultKeeper k;
    const auto t0 = Clock::now();
    k.decide(cableIsDefault(), t0);
    k.tookBack(true, k.decide(movedTo("Speakers"), t0 + 2s).from, "", t0 + 2s);
    k.decide(movedTo("Speakers"), t0 + 4s);
    CHECK(k.state() == KeeperState::GaveUp);
    k.decide(cableIsDefault(), t0 + 60s); // the user set it back
    CHECK(k.state() == KeeperState::Keeping);
    CHECK(k.problem("Line 1").empty());
    CHECK(k.decide(movedTo("Speakers"), t0 + 62s).takeBack);
}

TEST_CASE("default keeper: a move long after the last take-back is taken back again")
{
    DefaultKeeper k;
    const auto t0 = Clock::now();
    k.decide(cableIsDefault(), t0);
    k.tookBack(true, k.decide(movedTo("Speakers"), t0 + 2s).from, "", t0 + 2s);
    k.decide(cableIsDefault(), t0 + 4s);
    CHECK(k.decide(movedTo("Buds"), t0 + 2s + DefaultKeeper::kFightWindow + 1s).takeBack);
}

TEST_CASE("default keeper: off, unplugged or not allowed never takes it back")
{
    const auto t0 = Clock::now();
    {
        DefaultKeeper k;
        k.decide(cableIsDefault(), t0);
        KeeperView off = movedTo("Speakers");
        off.enabled = false;
        CHECK(!k.decide(off, t0 + 2s).takeBack);
        CHECK(k.state() == KeeperState::Off);
        CHECK(!k.decide(movedTo("Speakers"), t0 + 4s).takeBack); // has to be the default first again
    }
    {
        DefaultKeeper k;
        k.decide(cableIsDefault(), t0);
        KeeperView gone = movedTo("Speakers");
        gone.present = false;
        CHECK(!k.decide(gone, t0 + 2s).takeBack);
        CHECK(k.state() == KeeperState::Waiting);
    }
    {
        DefaultKeeper k;
        k.decide(cableIsDefault(), t0);
        KeeperView sandbox = movedTo("Speakers");
        sandbox.allowed = false;
        CHECK(!k.decide(sandbox, t0 + 2s).takeBack);
        CHECK(k.state() == KeeperState::NotAllowed);
    }
}

TEST_CASE("default keeper: a failed take-back is reported once per reason and tried again")
{
    DefaultKeeper k;
    const auto t0 = Clock::now();
    k.decide(cableIsDefault(), t0);
    auto act = k.decide(movedTo("Speakers"), t0 + 2s);
    CHECK(k.tookBack(false, act.from, "SetDefaultEndpoint failed: 0x80070005", t0 + 2s));
    CHECK(k.state() == KeeperState::Failed);
    CHECK(!k.problem("Line 1").empty());
    act = k.decide(movedTo("Speakers"), t0 + 4s);
    CHECK(act.takeBack);
    CHECK(!k.tookBack(false, act.from, "SetDefaultEndpoint failed: 0x80070005", t0 + 4s));
    CHECK(k.count() == 0u);
}

TEST_CASE("default keeper: another cable has to be the default first")
{
    DefaultKeeper k;
    const auto t0 = Clock::now();
    k.decide(cableIsDefault(), t0);
    KeeperView other = movedTo("Speakers");
    other.cableId = "cable 2";
    CHECK(!k.decide(other, t0 + 2s).takeBack);
    CHECK(k.state() == KeeperState::Waiting);
}

TEST_CASE("default keeper: a config loaded at startup takes back a default that moved meanwhile")
{
    // Line 3 became the default while the engine was stopped (0.13.9).
    DefaultKeeper k;
    k.arm();
    const auto act = k.decide(movedTo("Line 3"), Clock::now());
    CHECK(act.takeBack);
    CHECK(act.from == "Line 3");
}
