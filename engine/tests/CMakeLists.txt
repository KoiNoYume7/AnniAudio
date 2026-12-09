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

# Tests / Phase-0 POCs.
#
# These are manual verification tools and proof-of-concept programs, not an
# automated test suite. They are grouped here so the main src/ tree stays
# focused on the production libraries.

include_directories(
    ${CMAKE_CURRENT_SOURCE_DIR}/../core
    ${CMAKE_CURRENT_SOURCE_DIR}/../dsp
    ${CMAKE_CURRENT_SOURCE_DIR}/../third_party
)

add_executable(poc_eq poc_eq.cpp)

add_executable(poc_rnnoise poc_rnnoise.cpp)
target_link_libraries(poc_rnnoise PRIVATE rnnoise)

add_executable(poc_hrtf poc_hrtf.cpp)
target_link_libraries(poc_hrtf PRIVATE audio_dsp)

add_executable(poc_wasapi poc_wasapi.cpp)
target_link_libraries(poc_wasapi PRIVATE ole32 avrt)

add_executable(test_input_processor test_input_processor.cpp)
target_link_libraries(test_input_processor PRIVATE audio_core)

add_executable(test_new_pipeline test_new_pipeline.cpp)
target_link_libraries(test_new_pipeline PRIVATE audio_core)

add_executable(test_mixer_matrix test_mixer_matrix.cpp)
target_link_libraries(test_mixer_matrix PRIVATE audio_core)
