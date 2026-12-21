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

// Single-cable mode: every app plays into one virtual cable (the Windows
// default output, which nobody listens to). The mixer captures each app on the
// cable by process loopback and puts it in a group: the group an app rule
// names, else the default group. No per-app routing and no app restarts.

#pragma once

#include "audio_utils.hpp"

#include <cstdint>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

namespace anniaudio::core {

struct SingleCableConfig {
    std::string device;         // render endpoint name of the cable; empty = mode off
    std::string defaultGroup;   // group for apps no rule matches
    std::string restoreDefault; // Windows default output before the cable, to go back to
    bool keepDefault = true;    // take the Windows default back to the cable (default_keeper.hpp)
    bool enabled() const { return !device.empty(); }
};

// The semi-automatic assignment rules shared with the TUI
// (%APPDATA%\AnniAudio\app-rules.json): { "rules": [{ "match", "group" }],
// "ignore": [exe, ...] }. A match is an exe name, with * and ? wildcards.
struct AppRules {
    std::vector<std::pair<std::string, std::string>> rules; // lowercase pattern -> group
    std::vector<std::string> ignore;                        // lowercase exe names

    std::optional<std::string> groupFor(const std::string& exe) const;
    bool ignored(const std::string& exe) const;
};

// Parses app-rules.json text; anything malformed is skipped (empty rules).
AppRules parseAppRules(const std::string& text);

// Case-insensitive glob match with * (any run) and ? (one character).
bool globMatch(const std::string& pattern, const std::string& text);

struct CableApp {
    std::string exe;
    std::string group;  // where it went, or would go
    std::string reason; // why it is not in a group; empty when assigned
};

struct AssignmentPlan {
    std::vector<CableApp> assign;     // add an input for these, to this group
    std::vector<CableApp> unassigned; // playing on the cable, but not assigned (see reason)
};

// Apps actively playing on `cable` that no application input follows yet
// (`followed`: lowercase exe names). One entry per exe; the mixer itself and
// system sounds are skipped. `groups` are the group names that exist.
AssignmentPlan planAssignments(const std::vector<ApplicationInfo>& sessions, const std::string& cable,
                               uint32_t selfPid, const std::set<std::string>& followed, const AppRules& rules,
                               const std::string& defaultGroup, const std::vector<std::string>& groups);

} // namespace anniaudio::core
