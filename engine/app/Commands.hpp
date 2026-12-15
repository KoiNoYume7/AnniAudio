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

// The engine's subcommands (anniaudio-engine <command>).

#pragma once

#include "log.hpp"

#include <cstdint>
#include <optional>
#include <string>

namespace anniaudio::app {

int runList();                           // list audio endpoints
int runDefault(const std::string& hint); // set the default playback device
int runMidi(const std::string& arg);     // list MIDI inputs or monitor one

struct MixerOptions {
    std::string configPath; // empty: the user's main.json
    std::optional<uint16_t> port;
    std::optional<std::string> apiKey;
    std::optional<std::string> logFile; // "" disables the file
    anniaudio::log::Level consoleLevel = anniaudio::log::Level::Info;
    bool headless = false;     // no interactive stdin commands
    bool windowsVolume = true; // outputs follow their Windows volume (--no-windows-volume)
};

int runMixer(const MixerOptions& opt);
void printMixerUsage();

} // namespace anniaudio::app
