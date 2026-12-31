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

# AnniAudio engine: the C++ mixer (core, DSP, control API, CLI).

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Windows 11 target — require at least Win10 1903 API surface (0x0A000007)
add_compile_definitions(
    WINVER=0x0A00
    _WIN32_WINNT=0x0A00
    WIN32_LEAN_AND_MEAN
    NOMINMAX
    UNICODE
    _UNICODE
)

# Vendored header-only libraries (httplib, nlohmann) are included as <httplib/httplib.h> etc.
# The compiler works on several files of a target at once. `--parallel` alone
# only builds several targets at once, and most files are in two of them.
if(MSVC)
    add_compile_options(/MP)
endif()

# A .pdb next to each program, so a crash report names functions and lines. It
# changes nothing in the program itself (/OPT keeps it as small as without).
# /PDBALTPATH: the program names the file only, not the folder it was built in.
if(MSVC)
    add_compile_options($<$<CONFIG:Release>:/Z7>)
    add_link_options($<$<CONFIG:Release>:/DEBUG> $<$<CONFIG:Release>:/OPT:REF>
                     $<$<CONFIG:Release>:/OPT:ICF> $<$<CONFIG:Release>:/PDBALTPATH:$<TARGET_PROPERTY:NAME>.pdb>)
endif()

# --- Extra checks, for CI and by hand; each needs a build folder of its own ---
option(ANNI_ASAN "Find memory errors while the programs run (AddressSanitizer)" OFF)
option(ANNI_ANALYZE "Search our own code for mistakes while compiling (/analyze)" OFF)
if(MSVC AND ANNI_ASAN)
    add_compile_options(/fsanitize=address /Zi)
    add_link_options(/INCREMENTAL:NO /DEBUG)
    # Next to the programs, so they start without the compiler's folder on PATH.
    get_filename_component(ANNI_CL_DIR "${CMAKE_CXX_COMPILER}" DIRECTORY)
    file(COPY "${ANNI_CL_DIR}/clang_rt.asan_dynamic-x86_64.dll"
         DESTINATION "${CMAKE_RUNTIME_OUTPUT_DIRECTORY}/Release")
endif()

include_directories(${CMAKE_CURRENT_SOURCE_DIR}/third_party)

# --- RNNoise static library (Phase 0 POC + production use) ---
set(RNNOISE_SOURCES
    third_party/rnnoise/src/denoise.c
    third_party/rnnoise/src/rnn.c
    third_party/rnnoise/src/pitch.c
    third_party/rnnoise/src/kiss_fft.c
    third_party/rnnoise/src/celt_lpc.c
    third_party/rnnoise/src/nnet.c
    third_party/rnnoise/src/nnet_default.c
    third_party/rnnoise/src/parse_lpcnet_weights.c
    third_party/rnnoise/src/rnnoise_data.c
    third_party/rnnoise/src/rnnoise_tables.c
)
add_library(rnnoise STATIC ${RNNOISE_SOURCES})
target_include_directories(rnnoise PUBLIC
    third_party/rnnoise/include
    third_party/rnnoise/src
)
target_compile_definitions(rnnoise PRIVATE RNNOISE_BUILD)
if(MSVC)
    set_source_files_properties(${RNNOISE_SOURCES} PROPERTIES
        COMPILE_FLAGS "/wd4244 /wd4267 /wd4305 /wd4996")
endif()

# --- KissFFT static library (Phase 3: HRTF convolution) ---
# BSD-3 / Unlicensed. Default scalar type is float (no FIXED_POINT / USE_SIMD).
add_library(kissfft STATIC
    third_party/kissfft/kiss_fft.c
    third_party/kissfft/kiss_fftr.c)
target_include_directories(kissfft PUBLIC third_party/kissfft)
if(MSVC)
    set_target_properties(kissfft PROPERTIES COMPILE_FLAGS "/wd4244 /wd4305 /wd4996")
endif()

# --- libmysofa static library (Phase 3: SOFA HRTF reader) ---
# Vendored from hoene/libmysofa 1.3.5. gunzip.c needs a zlib inflate API, which
# we satisfy with miniz (third_party/miniz/zlib.h -> miniz.h) instead of full zlib.
set(MYSOFA_SOURCES
    third_party/libmysofa/src/hrtf/cache.c
    third_party/libmysofa/src/hrtf/check.c
    third_party/libmysofa/src/hrtf/easy.c
    third_party/libmysofa/src/hrtf/interpolate.c
    third_party/libmysofa/src/hrtf/kdtree.c
    third_party/libmysofa/src/hrtf/lookup.c
    third_party/libmysofa/src/hrtf/loudness.c
    third_party/libmysofa/src/hrtf/minphase.c
    third_party/libmysofa/src/hrtf/neighbors.c
    third_party/libmysofa/src/hrtf/reader.c
    third_party/libmysofa/src/hrtf/resample.c
    third_party/libmysofa/src/hrtf/spherical.c
    third_party/libmysofa/src/hrtf/tools.c
    third_party/libmysofa/src/hdf/btree.c
    third_party/libmysofa/src/hdf/dataobject.c
    third_party/libmysofa/src/hdf/fractalhead.c
    third_party/libmysofa/src/hdf/gcol.c
    third_party/libmysofa/src/hdf/gunzip.c
    third_party/libmysofa/src/hdf/superblock.c
    third_party/libmysofa/src/resampler/speex_resampler.c
    third_party/miniz/miniz.c)
add_library(mysofa STATIC ${MYSOFA_SOURCES})
target_include_directories(mysofa PUBLIC third_party/libmysofa/src/hrtf)
target_include_directories(mysofa PRIVATE
    third_party/libmysofa/src/hdf
    third_party/libmysofa/src/resampler
    third_party/miniz)
if(MSVC)
    set_source_files_properties(${MYSOFA_SOURCES} PROPERTIES
        COMPILE_FLAGS "/wd4244 /wd4267 /wd4305 /wd4996 /wd4018 /wd4101 /wd4133")
endif()

# --- Production DSP library (Phase 2 + Phase 3 spatializer) ---
add_library(audio_dsp STATIC
    dsp/eq.cpp
    dsp/noise_suppressor.cpp
    dsp/spatializer.cpp
    dsp/sweep_finder.cpp)
target_include_directories(audio_dsp PUBLIC dsp third_party/rnnoise/include)
target_link_libraries(audio_dsp PUBLIC rnnoise kissfft mysofa)

# --- Strict warnings for our own code --------------------------------------
# /W4 as errors; headers included with <...> (Windows SDK, vendored libraries)
# are treated as external and not warned about.
function(anni_strict_warnings target)
    if(MSVC)
        target_compile_options(${target} PRIVATE
            /W4 /WX /permissive- /utf-8
            /external:anglebrackets /external:W0)
        if(ANNI_ANALYZE)
            target_compile_options(${target} PRIVATE /analyze /analyze:external-)
        endif()
    endif()
endfunction()
anni_strict_warnings(audio_dsp)

# Our programs talk UTF-8 with Windows (see the file).
function(anni_utf8 target)
    if(MSVC)
        target_sources(${target} PRIVATE ${PROJECT_SOURCE_DIR}/engine/app/utf8.manifest)
    endif()
endfunction()

add_subdirectory(core)

# --- Control API (HTTP + SSE + WebSocket on the vendored cpp-httplib) --------
add_library(audio_server STATIC
    server/MixerControlServer.cpp
    server/ApiAccess.cpp
    server/ApiJson.cpp
    server/StateRoutes.cpp
    server/InputRoutes.cpp
    server/GroupRoutes.cpp
    server/OutputRoutes.cpp
    server/SceneRoutes.cpp
    server/SingleCableRoutes.cpp
    server/MicPathRoutes.cpp
    server/TestRoutes.cpp)
target_include_directories(audio_server PUBLIC server)
target_link_libraries(audio_server PUBLIC audio_core ws2_32)
# Every file here needs these two large headers; read them once.
target_precompile_headers(audio_server PRIVATE <httplib/httplib.h> <nlohmann/json.hpp>)
anni_strict_warnings(audio_server)

# --- anniaudio-engine: the mixer process -----------------------------------
add_executable(anniaudio-engine
    app/main.cpp
    app/MixerCommand.cpp
    app/WatchCommand.cpp
    app/DeviceCommands.cpp
    app/AppPaths.cpp)
target_include_directories(anniaudio-engine PRIVATE app)
target_link_libraries(anniaudio-engine PRIVATE audio_server audio_core audio_dsp ole32 avrt)
target_compile_definitions(anniaudio-engine PRIVATE ANNI_VERSION_STR="${PROJECT_VERSION}")
anni_strict_warnings(anniaudio-engine)
anni_utf8(anniaudio-engine)

# --- anniaudioctl: command-line client of the control API -------------------
add_executable(anniaudioctl cli/anniaudioctl.cpp)
target_include_directories(anniaudioctl PRIVATE cli)
target_link_libraries(anniaudioctl PRIVATE ws2_32)
target_compile_definitions(anniaudioctl PRIVATE ANNI_VERSION_STR="${PROJECT_VERSION}")
anni_strict_warnings(anniaudioctl)
anni_utf8(anniaudioctl)

# --- Unit tests (fast, no audio devices) -------------------------------------
option(ANNI_BUILD_UNIT_TESTS "Build the engine unit tests (engine/tests/unit)" ON)
if(ANNI_BUILD_UNIT_TESTS)
    enable_testing()
    add_subdirectory(tests/unit)
    add_subdirectory(tests/dsp)
endif()

# --- Everything `anniaudio.bat check` runs, as one target --------------------
# Naming five targets starts MSBuild five times (43 s with nothing to do).
if(ANNI_BUILD_UNIT_TESTS)
    add_custom_target(anniaudio-checked)
    add_dependencies(anniaudio-checked anniaudio-engine anniaudioctl
        anniaudio-unit-tests anniaudio-dsp-tests anniaudio-silent-player)
endif()

if(BUILD_TESTS)
    add_subdirectory(tests)
endif()
