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

// Audio devices that exist only inside this process, for tests
// (anniaudio-engine mixer --test-hooks --test-devices). With them on, the
// engine sees no real device at all: microphones that play a known tone,
// speakers that keep what they are given, and a virtual cable. They stand
// behind the same Windows interfaces as real devices (IMMDevice, IAudioClient,
// ...), so everything above them runs exactly as with real ones.
//
// Their clock ticks every 10 ms and waits until the engine has read and
// written each block. A busy machine makes the test slower, never different.

#pragma once

#include <windows.h>
#include <mmdeviceapi.h>
#include <wrl/client.h>

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace anniaudio::core::testdevices {

// Before the first device is opened. There is no way back.
void enable();
bool enabled();

Microsoft::WRL::ComPtr<IMMDeviceEnumerator> enumerator();
bool setDefault(const std::string& id); // of the test devices only

// Outputs: "Test Speakers" (the default), "Test Headphones" and the cable's
// playback side. Inputs: "Test Mic" (the default; 440 Hz left, 660 Hz right,
// 48 kHz), "Test Voice" (1000 Hz, mono, 44.1 kHz) and the cable's recording
// side, which records what is played into the cable.
inline constexpr const char* kCable = "Test Line (Virtual Audio Cable)";

struct Change {
    std::optional<bool> connected; // unplug it, or plug it in again
    std::optional<double> ppm;     // how much faster than nominal its clock runs
    std::optional<float> level;    // a microphone's tone, 0..1 (starts at 0.25)
};
bool change(const std::string& name, const Change& c); // false: no such device

// The last `frames` frames (stereo, 48 kHz) an output played; silence where
// it had nothing to play. `total`: how many it has played since the start.
// At most kKeptSeconds back. False: no such output.
inline constexpr uint32_t kKeptSeconds = 20;
bool recording(const std::string& name, size_t frames, std::vector<float>& out, uint64_t& total);

} // namespace anniaudio::core::testdevices
