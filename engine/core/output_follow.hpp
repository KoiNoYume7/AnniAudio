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

// The automatic output ("Automatic output"): an output that plays on the
// headphones or speakers connected most recently, the way Windows follows
// plugging and Bluetooth. A device that connects goes to the front of the
// order; when it goes away the one before takes over. Virtual cables and
// Bluetooth hands-free endpoints are never used; a display (HDMI/DisplayPort:
// a monitor or TV turning on) joins at the back instead of taking over.
//
// Pure logic: the matrix lists the devices every 2 s and asks for the pick.

#pragma once

#include <set>
#include <string>
#include <vector>

namespace anniaudio::core {

inline constexpr const char* kAutoOutputName = "Automatic output";

struct FollowDevice {
    std::string name;
    int formFactor = -1;    // PKEY_AudioEndpoint_FormFactor (9 = a display)
    std::string enumerator; // the driver's bus: BTHENUM, USB, HDAUDIO, ROOT (virtual), ...
};

// Whether an active output device may be the automatic output at all.
bool canFollow(const FollowDevice& d);

class FollowOrder {
public:
    // The saved order (most recent first); the next update() only fills in.
    void load(std::vector<std::string> order);
    const std::vector<std::string>& order() const { return order_; }

    // Feed the active output devices; windowsDefault seeds an empty order.
    // Devices that were not there last time move to the front (displays and
    // the first call excepted). Returns whether the order changed.
    bool update(const std::vector<FollowDevice>& present, const std::string& windowsDefault);
    // "Use this one now": to the front. False if it cannot follow.
    bool promote(const std::string& name, const std::vector<FollowDevice>& present);
    // The device to play on: the first present one in the order; "" if none.
    std::string pick(const std::vector<FollowDevice>& present) const;

private:
    std::vector<std::string> order_;
    std::set<std::string> lastSeen_;
    bool primed_ = false;
};

} // namespace anniaudio::core
