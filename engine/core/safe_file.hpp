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

#include <filesystem>
#include <string>

namespace anniaudio::core {

struct SafeWriteOptions {
    // Also keep the new text as <file>.bak: what the engine starts from when the
    // file is broken later (an edit by hand, a disk fault). Best effort.
    bool keepBackup = false;
    bool crashHalfway = false; // test hook: the process ends in the middle
};

// Replaces a file in one step. Whatever happens meanwhile, a crash, a kill or a
// power cut, the file holds the old text or the new one, never a part or an
// empty file: the text goes to <file>.tmp, is flushed to the disk itself (not
// only to Windows' memory) and only then renamed over the file.
// False with the reason when it cannot; the old file is then untouched.
bool writeFileSafely(const std::filesystem::path& file, const std::string& text, std::string* error = nullptr,
                     const SafeWriteOptions& options = {});

} // namespace anniaudio::core
