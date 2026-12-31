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

// Where the engine keeps the user's data. Nothing is written next to the code:
//
//   config  %APPDATA%\AnniAudio          mixers\main.json, scenes\, hotkeys.json
//   data    %LOCALAPPDATA%\AnniAudio     logs\mixer.log, state\, crashes\
//
// ANNIAUDIO_CONFIG_DIR and ANNIAUDIO_DATA_DIR override both (tests, portable
// setups).

#pragma once

#include <filesystem>

namespace anniaudio::app {

namespace fs = std::filesystem;

fs::path configDir();
fs::path dataDir();

fs::path defaultMixerConfig(); // <config>\mixers\main.json
fs::path defaultLogFile();     // <data>\logs\mixer.log
fs::path crashDir();           // <data>\crashes

// The mixer config an explicit path resolves to when it names the
// example config in the repository (config\mixers\default.json): that is a
// template, so changes are autosaved to the user's main.json instead.
fs::path autosavePathFor(const fs::path& configPath);

// The repository's starter app rules (config\app-rules.json) in a build tree
// or under ANNI_ROOT; empty when there is none (an installed engine).
fs::path appRulesTemplate();

} // namespace anniaudio::app
