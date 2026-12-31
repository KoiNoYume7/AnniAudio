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

#include "safe_file.hpp"
#include "audio_utils.hpp"
#include "log.hpp"

#include <windows.h>

#include <algorithm>
#include <mutex>
#include <system_error>

namespace anniaudio::core {
namespace {

std::string reason(DWORD code)
{
    return std::error_code(static_cast<int>(code), std::system_category()).message();
}

// Windows refuses to replace a file another program has open (a virus scanner,
// a test reading it): that lasts milliseconds, so try again.
template <typename Fn> DWORD retried(Fn&& tryIt)
{
    DWORD code = ERROR_SUCCESS;
    for (int attempt = 0; attempt < 5; ++attempt) {
        if (attempt > 0) Sleep(20u << attempt);
        if (tryIt()) return ERROR_SUCCESS;
        code = GetLastError();
        if (code != ERROR_ACCESS_DENIED && code != ERROR_SHARING_VIOLATION) break;
    }
    return code;
}

DWORD writeAndFlush(const std::filesystem::path& file, const char* data, size_t size)
{
    HANDLE f = INVALID_HANDLE_VALUE;
    const DWORD opened = retried([&] {
        f = CreateFileW(file.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL,
                        nullptr);
        return f != INVALID_HANDLE_VALUE;
    });
    if (opened != ERROR_SUCCESS) return opened;
    DWORD code = ERROR_SUCCESS;
    while (size > 0 && code == ERROR_SUCCESS) {
        const auto part = static_cast<DWORD>(std::min<size_t>(size, 1u << 20));
        DWORD written = 0;
        if (!WriteFile(f, data, part, &written, nullptr)) {
            code = GetLastError();
        } else if (written == 0) {
            code = ERROR_WRITE_FAULT;
        }
        data += written;
        size -= written;
    }
    if (code == ERROR_SUCCESS && !FlushFileBuffers(f)) code = GetLastError();
    CloseHandle(f);
    return code;
}

} // namespace

bool writeFileSafely(const std::filesystem::path& file, const std::string& text, std::string* error,
                     const SafeWriteOptions& options)
{
    // Two saves of one file would share its .tmp.
    static std::mutex one;
    std::lock_guard<std::mutex> lk(one);

    std::filesystem::path tmp = file;
    tmp += ".tmp";
    if (options.crashHalfway) {
        writeAndFlush(tmp, text.data(), text.size() / 2);
        TerminateProcess(GetCurrentProcess(), 0xDEAD);
    }
    DWORD code = writeAndFlush(tmp, text.data(), text.size());
    if (code == ERROR_SUCCESS) {
        if (options.keepBackup) {
            // Before the rename, so whatever the file holds the copy holds too,
            // even when the engine is killed right after.
            std::filesystem::path backup = file;
            backup += ".bak";
            if (!CopyFileW(tmp.c_str(), backup.c_str(), FALSE))
                ANNI_LOGD("files", "could not keep '%s': %s", wideToUtf8(backup.c_str()).c_str(),
                          reason(GetLastError()).c_str());
        }
        code = retried([&] {
            return MoveFileExW(tmp.c_str(), file.c_str(),
                               MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0;
        });
        if (code == ERROR_SUCCESS) return true;
    }
    if (error) *error = "cannot write '" + wideToUtf8(file.c_str()) + "': " + reason(code);
    DeleteFileW(tmp.c_str());
    return false;
}

} // namespace anniaudio::core
