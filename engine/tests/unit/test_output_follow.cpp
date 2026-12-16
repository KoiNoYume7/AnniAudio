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

// The automatic output: which connected device it plays on.

#include "UnitTest.hpp"

#include "output_follow.hpp"

using namespace anniaudio::core;

namespace {

const FollowDevice kSpeakers{ "Speakers (Realtek(R) Audio)", 1, "INTELAUDIO" };
const FollowDevice kCrusher{ "Headphones (Crusher ANC 2)", 3, "BTHENUM" };
const FollowDevice kCrusherCall{ "Headset (Crusher ANC 2 Hands-Free)", 5, "BTHHFENUM" };
const FollowDevice kJbl{ "Speakers (JBL Charge 6)", 1, "BTHENUM" };
const FollowDevice kLine1{ "Line 1 (Virtual Audio Cable)", 2, "ROOT" };
const FollowDevice kTv{ "SAMSUNG (HD Audio Driver for Display Audio)", 9, "HDAUDIO" };

} // namespace

TEST_CASE("auto output: cables and hands-free endpoints never play it")
{
    CHECK(canFollow(kSpeakers));
    CHECK(canFollow(kCrusher));
    CHECK(canFollow(kTv));
    CHECK(!canFollow(kCrusherCall));
    CHECK(!canFollow(kLine1));
    CHECK(!canFollow({ "CABLE Input (VB-Audio Virtual Cable)", 1, "MMDEVAPI" }));
    CHECK(!canFollow({ kAutoOutputName, 1, "USB" }));
}

TEST_CASE("auto output: starts on the Windows default, displays last")
{
    FollowOrder f;
    CHECK(f.update({ kTv, kSpeakers, kLine1, kJbl }, kJbl.name));
    CHECK(f.pick({ kTv, kSpeakers, kLine1, kJbl }) == kJbl.name);
    REQUIRE(f.order().size() == 3u);
    CHECK(f.order()[1] == kSpeakers.name);
    CHECK(f.order()[2] == kTv.name);

    // A cable as the default (single-cable mode) is skipped.
    FollowOrder g;
    g.update({ kLine1, kSpeakers, kTv }, kLine1.name);
    CHECK(g.pick({ kLine1, kSpeakers, kTv }) == kSpeakers.name);
}

TEST_CASE("auto output: the newest connected device wins, the one before comes back")
{
    FollowOrder f;
    f.update({ kSpeakers }, kSpeakers.name);
    CHECK(f.pick({ kSpeakers }) == kSpeakers.name);

    // Bluetooth headphones connect (with their hands-free endpoint).
    CHECK(f.update({ kSpeakers, kCrusher, kCrusherCall }, kSpeakers.name));
    CHECK(f.pick({ kSpeakers, kCrusher, kCrusherCall }) == kCrusher.name);
    // Then a speaker; then it goes away: back to the headphones.
    f.update({ kSpeakers, kCrusher, kJbl }, kSpeakers.name);
    CHECK(f.pick({ kSpeakers, kCrusher, kJbl }) == kJbl.name);
    f.update({ kSpeakers, kCrusher }, kSpeakers.name);
    CHECK(f.pick({ kSpeakers, kCrusher }) == kCrusher.name);
    // Headphones off too: the built-in speakers.
    f.update({ kSpeakers }, kSpeakers.name);
    CHECK(f.pick({ kSpeakers }) == kSpeakers.name);
    // Staying connected is not connecting again.
    CHECK(!f.update({ kSpeakers }, kSpeakers.name));

    // A TV turning on does not take over; it is used when nothing else is.
    f.update({ kSpeakers, kTv }, kSpeakers.name);
    CHECK(f.pick({ kSpeakers, kTv }) == kSpeakers.name);
    CHECK(f.pick({ kTv }) == kTv.name);
    CHECK(f.pick({ kLine1 }).empty());
}

TEST_CASE("auto output: a saved order survives a restart, and a device can be chosen")
{
    FollowOrder f;
    f.load({ kCrusher.name, kSpeakers.name, kCrusher.name, "" });
    REQUIRE(f.order().size() == 2u);
    // Connected while the engine was off is not "just now": the saved order
    // rules, a device it did not know joins at the back.
    CHECK(f.update({ kSpeakers, kJbl, kCrusher }, kJbl.name));
    REQUIRE(f.order().size() == 3u);
    CHECK(f.order()[2] == kJbl.name);
    CHECK(f.pick({ kSpeakers, kJbl, kCrusher }) == kCrusher.name);

    CHECK(f.promote(kSpeakers.name, { kSpeakers, kJbl, kCrusher }));
    CHECK(f.pick({ kSpeakers, kJbl, kCrusher }) == kSpeakers.name);
    CHECK(!f.promote(kLine1.name, { kLine1 }));            // a cable
    CHECK(!f.promote(kJbl.name, { kSpeakers, kCrusher })); // not connected
}
