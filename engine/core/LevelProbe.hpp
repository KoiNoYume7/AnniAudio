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

#pragma once

#include <memory>
#include <string>

namespace anniaudio::core {

// Reads a recording device only to measure its level: the mic path checks
// that the processed mic really comes out of the cable's recording side (what
// Discord and friends hear). Shared mode, so other apps keep using the device;
// nothing is played or changed.
class LevelProbe {
public:
    LevelProbe();
    ~LevelProbe();
    LevelProbe(const LevelProbe&) = delete;
    LevelProbe& operator=(const LevelProbe&) = delete;

    // Opens `device` (a recording endpoint, by name) and starts reading.
    bool start(const std::string& device, std::string* error = nullptr);
    void stop();

    const std::string& device() const;
    // Reading right now; false after stop() or once the device went away.
    bool running() const;
    // The highest level over about the last second (linear, 0..1).
    float peak() const;

private:
    class Impl;
    std::unique_ptr<Impl> p;
};

// The mic path's end-to-end verdict from the last second's peaks: what went
// into the cable (`sent`) and what came out of its recording side
// (`received`). "unknown" (the recording side is not being read), "quiet"
// (nothing sent: nothing to compare), "ok", or "missing". The recording side
// may be quieter (the cable's Windows volume applies), down to -26 dB.
const char* classifyMicSignal(bool probing, float sent, float received);

} // namespace anniaudio::core
