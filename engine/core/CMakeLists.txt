# AnniAudio - system-wide audio mixer for Windows 11
# Copyright (C) 2026 KoiNoYume7
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

add_library(audio_core STATIC
    audio_utils.cpp
    AudioMixerMatrix.cpp
    AudioMixerMatrix_config.cpp
    AudioMixerMatrix_devices.cpp
    AudioMixerMatrix_modes.cpp
    AudioMixerMatrix_soundtest.cpp
    crash_report.cpp
    default_fallback.cpp
    default_keeper.cpp
    DriftReader.cpp
    global_hotkeys.cpp
    GroupBus.cpp
    InputProcessor.cpp
    LevelProbe.cpp
    log.cpp
    OutputMixer.cpp
    output_follow.cpp
    midi_input.cpp
    process_utils.cpp
    safe_file.cpp
    single_cable.cpp
    test_devices.cpp
)
target_include_directories(audio_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
target_link_libraries(audio_core PUBLIC ole32 avrt winmm dbghelp audio_dsp)
anni_strict_warnings(audio_core)
