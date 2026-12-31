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

# Engine unit tests: fast, deterministic, no audio devices.
add_executable(anniaudio-unit-tests
    main.cpp
    test_ring_buffer.cpp
    test_app_paths.cpp
    test_api_access.cpp
    test_api_json.cpp
    test_process_utils.cpp
    test_single_cable.cpp
    test_mic_signal.cpp
    test_drift_reader.cpp
    test_group_bus.cpp
    test_sweep_finder.cpp
    test_default_fallback.cpp
    test_default_keeper.cpp
    test_output_follow.cpp
    test_audio_utils.cpp
    test_safe_file.cpp
    ${CMAKE_CURRENT_SOURCE_DIR}/../../app/AppPaths.cpp)
target_include_directories(anniaudio-unit-tests PRIVATE . ../../app)
target_link_libraries(anniaudio-unit-tests PRIVATE audio_server audio_core audio_dsp)
anni_strict_warnings(anniaudio-unit-tests)
anni_utf8(anniaudio-unit-tests)
add_test(NAME engine-unit-tests COMMAND anniaudio-unit-tests)

# Plays silence on one output device, so API tests get an active app session
# there without making a sound (single-cable mode tests).
add_executable(anniaudio-silent-player silent_player.cpp)
target_link_libraries(anniaudio-silent-player PRIVATE audio_core)
anni_strict_warnings(anniaudio-silent-player)
anni_utf8(anniaudio-silent-player)
