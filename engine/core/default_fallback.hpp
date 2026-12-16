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

// Windows default devices while the engine is down. When the default output
// is a cable the mixer records, or the default recording device is a cable the
// mixer plays into, nothing reaches it once the engine stops: the watchdog
// (`anniaudio-engine watch`) then makes a real device the default, and takes the
// cable back when the engine runs again — only if the default is still the
// device it chose (a change the user made is left alone).
//
// The engine works out the plan (planFallback, every 2 s, served in
// /api/health); the watchdog acts on it. Pure logic, no COM, so it is tested
// without touching the user's defaults.

#pragma once

#include "audio_utils.hpp"

#include <nlohmann/json.hpp>

#include <string>
#include <vector>

namespace anniaudio::core {

struct FallbackDevice {
    std::string id;
    std::string name;
};

// One direction: while `cable` is the default, `real` stands in for it.
struct FallbackStep {
    bool capture = false; // the default recording device (else the default output)
    FallbackDevice cable;
    FallbackDevice real;
};

// What the mixer uses, by device name, for planFallback.
struct FallbackUse {
    std::vector<std::string> recordedOutputs; // output endpoints it records (device inputs, cables)
    std::vector<std::string> outputs;         // its outputs, the ones playing first
    std::vector<std::string> microphones;     // recording devices it records, the mic group's first
    std::string restoreOutput;                // the default output before single-cable mode
    std::string restoreRecording;             // the default recording device before the mic path
};

bool looksLikeVirtualCable(const std::string& name);
// The recording side of a cable output, by name: the same name (Virtual Audio
// Cable's "Line 1") or VB-Cable's "CABLE Input" -> "CABLE Output".
bool isCableRecordingSide(const std::string& output, const std::string& recording);

// At most one step per direction; empty when the defaults need no help.
std::vector<FallbackStep> planFallback(const std::vector<EndpointInfo>& endpoints, const FallbackUse& use);

// The watchdog's decisions, against the endpoints as they are now:
// - fallback: the steps whose cable is still the default and whose real device is present;
// - take back: the recorded steps whose real device is still the default (the
//   user did not change it) and whose cable is present.
std::vector<FallbackStep> stepsToFallBack(const std::vector<FallbackStep>& plan,
                                          const std::vector<EndpointInfo>& endpoints);
std::vector<FallbackStep> stepsToTakeBack(const std::vector<FallbackStep>& done,
                                          const std::vector<EndpointInfo>& endpoints);

nlohmann::json fallbackJson(const std::vector<FallbackStep>& steps);
std::vector<FallbackStep> fallbackFromJson(const nlohmann::json& j); // ignores malformed entries

} // namespace anniaudio::core
