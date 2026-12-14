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

#include "process_utils.hpp"

#include "audio_utils.hpp"

#include <windows.h>

#include <tlhelp32.h>

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <unordered_set>

namespace anniaudio::core {

namespace {

uint64_t creationTime(uint32_t pid)
{
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!h) return 0;
    FILETIME created{}, exited{}, kernel{}, user{};
    uint64_t t = 0;
    if (GetProcessTimes(h, &created, &exited, &kernel, &user)) {
        t = (static_cast<uint64_t>(created.dwHighDateTime) << 32) | created.dwLowDateTime;
    }
    CloseHandle(h);
    return t;
}

} // namespace

std::string lowerAscii(std::string s)
{
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

std::vector<ProcessEntry> listProcesses()
{
    std::vector<ProcessEntry> out;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snap == INVALID_HANDLE_VALUE) return out;
    PROCESSENTRY32W pe{};
    pe.dwSize = sizeof(pe);
    for (BOOL ok = Process32FirstW(snap, &pe); ok; ok = Process32NextW(snap, &pe)) {
        ProcessEntry e;
        e.pid = pe.th32ProcessID;
        e.parentPid = pe.th32ParentProcessID;
        e.exe = lowerAscii(wideToUtf8(pe.szExeFile));
        out.push_back(std::move(e));
    }
    CloseHandle(snap);
    return out;
}

bool isExecutableName(const std::string& source)
{
    if (source.empty()) return false;
    const bool digits = std::all_of(source.begin(), source.end(),
                                    [](char c) { return std::isdigit(static_cast<unsigned char>(c)); });
    return !digits;
}

uint32_t findAppRoot(const std::vector<ProcessEntry>& processes, const std::string& exe)
{
    const std::string want = lowerAscii(exe);
    std::unordered_set<uint32_t> matching;
    for (const auto& p : processes)
        if (p.exe == want) matching.insert(p.pid);
    if (matching.empty()) return 0;

    // Oldest root first; an unknown creation time (0) sorts last, then by pid.
    uint32_t best = 0;
    uint64_t bestKey = UINT64_MAX;
    for (const auto& p : processes) {
        if (p.exe != want || matching.count(p.parentPid)) continue; // not a root
        const uint64_t t = p.createdAt ? p.createdAt : creationTime(p.pid);
        const uint64_t key = t ? t : UINT64_MAX;
        if (!best || key < bestKey || (key == bestKey && p.pid < best)) {
            best = p.pid;
            bestKey = key;
        }
    }
    // No root: every match has a matching parent (a cycle through reused pids).
    return best ? best : *std::min_element(matching.begin(), matching.end());
}

std::string exeOfPid(const std::vector<ProcessEntry>& processes, uint32_t pid)
{
    for (const auto& p : processes)
        if (p.pid == pid) return p.exe;
    return {};
}

} // namespace anniaudio::core
