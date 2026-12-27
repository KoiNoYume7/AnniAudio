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

// Finding an application's processes by executable name, for application
// inputs that follow an app across restarts ("spotify.exe" instead of a
// process ID).

#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace anniaudio::core {

struct ProcessEntry {
    uint32_t pid = 0;
    uint32_t parentPid = 0;
    std::string exe;        // executable file name, lower case (e.g. "spotify.exe")
    uint64_t createdAt = 0; // FILETIME ticks; 0 if unknown (e.g. elevated process)
};

// Every running process (a Toolhelp snapshot: 20 ms with 365 processes, so not
// for anything that runs often).
std::vector<ProcessEntry> listProcesses();

// True if `source` names an executable ("spotify.exe") rather than a process ID.
bool isExecutableName(const std::string& source);

// Lower-case ASCII copy, for comparing executable names.
std::string lowerAscii(std::string s);

// The process to capture for `exe` (case-insensitive): its root, i.e. a process
// with that name whose parent has a different name, so that capturing its
// process tree covers child processes (browsers play audio from children).
// With several roots (an app started twice) the oldest wins. 0 = not running.
uint32_t findAppRoot(const std::vector<ProcessEntry>& processes, const std::string& exe);

// The executable name of `pid`, lower case; empty if there is no such process.
std::string exeOfPid(const std::vector<ProcessEntry>& processes, uint32_t pid);

} // namespace anniaudio::core
