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

// The watchdog's fallback for the Windows defaults: what it plans, when it
// acts and when it takes them back. Pure logic: no default is changed here.

#include "UnitTest.hpp"

#include "default_fallback.hpp"

using namespace anniaudio::core;

namespace {

EndpointInfo ep(const char* id, const char* name, bool render, bool isDefault = false)
{
    return EndpointInfo{ id, name, render, false, isDefault };
}

// Like the desktop PC: Line 2 is the default recording device (the mic path).
std::vector<EndpointInfo> desk(bool line2Default = true, bool jblDefault = true)
{
    return { ep("spk", "Speakers (Realtek(R) Audio)", true),
             ep("l1o", "Line 1 (Virtual Audio Cable)", true),
             ep("l2o", "Line 2 (Virtual Audio Cable)", true),
             ep("jbl", "Speakers (JBL Charge 6)", true, jblDefault),
             ep("mic", "Microphone Array (Intel)", false, !line2Default),
             ep("l1i", "Line 1 (Virtual Audio Cable)", false),
             ep("l2i", "Line 2 (Virtual Audio Cable)", false, line2Default) };
}

FallbackUse micPathUse()
{
    FallbackUse u;
    u.outputs = { "Headphones (Crusher)", "Line 2 (Virtual Audio Cable)", "Speakers (Realtek(R) Audio)" };
    u.microphones = { "Microphone Array (Intel)" };
    return u;
}

} // namespace

TEST_CASE("default fallback: cables are told by name")
{
    CHECK(looksLikeVirtualCable("Line 2 (Virtual Audio Cable)"));
    CHECK(looksLikeVirtualCable("CABLE Input (VB-Audio Virtual Cable)"));
    CHECK(looksLikeVirtualCable("VoiceMeeter Input"));
    CHECK(!looksLikeVirtualCable("Speakers (Realtek(R) Audio)"));
    CHECK(isCableRecordingSide("Line 2 (Virtual Audio Cable)", "line 2 (virtual audio cable)"));
    CHECK(isCableRecordingSide("CABLE Input (VB-Audio Virtual Cable)",
                               "CABLE Output (VB-Audio Virtual Cable)"));
    CHECK(!isCableRecordingSide("Headphones (Crusher)", "Headset (Crusher)"));
}

TEST_CASE("default fallback: a mic cable the mixer plays into gets the real mic")
{
    const auto plan = planFallback(desk(), micPathUse());
    REQUIRE(plan.size() == 1u);
    CHECK(plan[0].capture);
    CHECK(plan[0].cable.id == "l2i");
    CHECK(plan[0].real.id == "mic");

    // The device the mic path replaced wins when it is there.
    auto u = micPathUse();
    u.restoreRecording = "Line 1 (Virtual Audio Cable)"; // a cable: never a stand-in
    CHECK(planFallback(desk(), u)[0].real.id == "mic");

    // Nothing to do: the default is a real mic, or a cable the mixer does not feed.
    CHECK(planFallback(desk(false), micPathUse()).empty());
    u = micPathUse();
    u.outputs = { "Speakers (Realtek(R) Audio)" };
    CHECK(planFallback(desk(), u).empty());
    // No real recording device to fall back to.
    auto eps = desk();
    eps.erase(eps.begin() + 4);
    CHECK(planFallback(eps, micPathUse()).empty());
}

TEST_CASE("default fallback: a recorded cable output gets a real output, playing ones first")
{
    auto eps = desk(false, false);
    eps[1].isDefault = true; // Line 1 is the default output, the mixer records it
    FallbackUse u;
    u.recordedOutputs = { "Line 1 (Virtual Audio Cable)" };
    u.outputs = { "Line 2 (Virtual Audio Cable)", "Speakers (JBL Charge 6)", "Speakers (Realtek(R) Audio)" };
    auto plan = planFallback(eps, u);
    REQUIRE(plan.size() == 1u);
    CHECK(!plan[0].capture);
    CHECK(plan[0].cable.id == "l1o");
    CHECK(plan[0].real.id == "jbl"); // the first output that is not a cable

    u.restoreOutput = "Speakers (Realtek(R) Audio)"; // single-cable mode's "before"
    CHECK(planFallback(eps, u)[0].real.id == "spk");

    u.recordedOutputs.clear(); // a cable nobody records: leave it
    CHECK(planFallback(eps, u).empty());
}

TEST_CASE("default fallback: acts only while the cable is the default, takes back only its own change")
{
    const auto plan = planFallback(desk(), micPathUse());
    CHECK(stepsToFallBack(plan, desk()).size() == 1u);
    CHECK(stepsToFallBack(plan, desk(false)).empty()); // already a real one
    auto noMic = desk();
    noMic.erase(noMic.begin() + 4);
    CHECK(stepsToFallBack(plan, noMic).empty()); // the stand-in is gone

    // After the fallback the real mic is the default: take Line 2 back.
    CHECK(stepsToTakeBack(plan, desk(false)).size() == 1u);
    // The user picked another device meanwhile (here Line 2 itself, or Line 1): leave it.
    CHECK(stepsToTakeBack(plan, desk(true)).empty());
    auto other = desk(false);
    other[4].isDefault = false;
    other[5].isDefault = true;
    CHECK(stepsToTakeBack(plan, other).empty());
    // The cable is not there (yet): nothing now.
    auto noCable = desk(false);
    noCable.pop_back();
    CHECK(stepsToTakeBack(plan, noCable).empty());
}

TEST_CASE("default fallback: steps survive JSON, malformed ones are dropped")
{
    const auto plan = planFallback(desk(), micPathUse());
    const auto back = fallbackFromJson(fallbackJson(plan));
    REQUIRE(back.size() == 1u);
    CHECK(back[0].capture && back[0].cable.id == "l2i" && back[0].real.name == "Microphone Array (Intel)");
    CHECK(fallbackFromJson(nlohmann::json::parse(R"([{"capture": true}, 5, {"capture": false,
        "cable": {"id": ""}, "real": {"id": "x"}}])"))
              .empty());
    CHECK(fallbackFromJson(nlohmann::json::object()).empty());
}
