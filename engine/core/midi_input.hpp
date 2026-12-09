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

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace anniaudio::midi {

struct MidiMessage {
    uint8_t status = 0;
    uint8_t data1  = 0;
    uint8_t data2  = 0;
};

// Lightweight Windows MIDI input wrapper.
class MidiInput {
public:
    using Callback = std::function<void(const MidiMessage&)>;

    MidiInput();
    ~MidiInput();

    MidiInput(const MidiInput&) = delete;
    MidiInput& operator=(const MidiInput&) = delete;

    // Find an input device whose name contains nameHint and open it.
    bool open(const std::string& nameHint, Callback cb);
    void close();
    bool isOpen() const noexcept;

    static std::vector<std::string> listDevices();

private:
    class Impl;
    std::unique_ptr<Impl> m_impl;
};

} // namespace anniaudio::midi
