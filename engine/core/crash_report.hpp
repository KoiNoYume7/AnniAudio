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

// Crash reports. When the process crashes it leaves two files behind:
//
//   <folder>\<program>-20261230-142233-<pid>.txt   what happened and where: readable
//   <folder>\<program>-20261230-142233-<pid>.dmp   the same for a debugger
//
// They stay on this PC. The .dmp holds parts of the program's memory, so it can
// contain device names, the config and its API key.
//
// Not caught: a process ended from outside (Task Manager, the watchdog) and
// Windows' own emergency stop (__fastfail, for example on a damaged heap).

#pragma once

#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>

namespace anniaudio::core::crash {

struct Report {
    std::filesystem::path file; // the .txt
    int64_t at = 0;             // Unix time
    std::string what;           // its first line
};

// From now on a crash of this process leaves a report in `folder`. Deletes all
// but the newest few. Once per process.
void install(const std::filesystem::path& folder, const std::string& program, const std::string& version);

// The newest report of an earlier run of this program, as found by install().
std::optional<Report> previous();

// The report the process `pid` of `program` left, if any.
std::optional<Report> find(const std::filesystem::path& folder, const std::string& program, uint32_t pid);

// Test hook: crash now. "access", "throw", "abort" or "overflow" (the stack).
bool crashNow(const std::string& how);

} // namespace anniaudio::core::crash
