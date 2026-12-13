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

#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace anniaudio::core {

struct HotkeyConfig {
    std::string keys;   // e.g. "Ctrl+Alt+M"
    std::string action; // toggle_group_mute, nudge_group_volume, toggle_output_mute, nudge_output_volume,
                        // set_input_direction, nudge_input_azimuth
    std::string group;  // group name for group actions
    std::string output; // output name for output actions
    std::string input;  // input name for input actions
    int delta = 0;      // percent or degrees delta
};

// Minimal global hotkey handler for the mixer. Reads a JSON config, registers
// Win32 RegisterHotKey combinations on a hidden window, and dispatches actions
// on a background thread's message loop. The callback runs on that thread.
class GlobalHotkeys {
public:
    using Callback = std::function<void(const HotkeyConfig&)>;

    GlobalHotkeys();
    ~GlobalHotkeys();

    GlobalHotkeys(const GlobalHotkeys&) = delete;
    GlobalHotkeys& operator=(const GlobalHotkeys&) = delete;

    bool load(const std::string& path);
    bool start(Callback cb);
    void stop();
    bool running() const;

    const std::vector<HotkeyConfig>& config() const { return _config; }

private:
    class Impl;
    std::unique_ptr<Impl> p;
    std::vector<HotkeyConfig> _config;
};

} // namespace anniaudio::core
