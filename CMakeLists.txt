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

cmake_minimum_required(VERSION 3.20)

# The version lives in one place: the VERSION file at the repository root.
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/VERSION" ANNI_VERSION_RAW LIMIT_COUNT 1)
string(STRIP "${ANNI_VERSION_RAW}" ANNI_VERSION)
project(AnniAudio VERSION ${ANNI_VERSION} LANGUAGES CXX C)
# Re-run the configure step when VERSION changes. Without this an existing build
# folder kept the version it was configured with, and the engine reported it.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/VERSION")

option(BUILD_TESTS "Build the 3D audio listening aid (engine/tests/poc_hrtf.cpp)" OFF)

# Every executable lands in build/bin/<Config>/.
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/lib)
set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/lib)

add_subdirectory(engine)

message(STATUS "AnniAudio ${PROJECT_VERSION}")
