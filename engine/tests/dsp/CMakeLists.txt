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

# DSP tests: the engine's own EQ, denoise and 3D code, offline. They link only
# audio_dsp, so they build in seconds without the engine.
add_executable(anniaudio-dsp-tests
    ../unit/main.cpp
    test_eq.cpp
    test_noise_suppressor.cpp
    test_spatializer.cpp)
target_include_directories(anniaudio-dsp-tests PRIVATE ../unit)
target_link_libraries(anniaudio-dsp-tests PRIVATE audio_dsp)
target_compile_definitions(anniaudio-dsp-tests PRIVATE
    ANNI_HRTF_FILE="${PROJECT_SOURCE_DIR}/assets/hrtf/mit_kemar.sofa")
anni_strict_warnings(anniaudio-dsp-tests)
add_test(NAME engine-dsp-tests COMMAND anniaudio-dsp-tests)
