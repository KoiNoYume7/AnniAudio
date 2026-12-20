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

// Small audio helpers: which device failures are normal (logged at info).

#include "UnitTest.hpp"

#include "audio_utils.hpp"

using namespace anniaudio::core;

TEST_CASE("audio utils: an unplugged device or a restarting audio service went away")
{
    CHECK(deviceWentAway(AUDCLNT_E_DEVICE_INVALIDATED));
    CHECK(deviceWentAway(AUDCLNT_E_SERVICE_NOT_RUNNING));
}

TEST_CASE("audio utils: other failures are errors")
{
    CHECK(!deviceWentAway(E_FAIL));
    CHECK(!deviceWentAway(AUDCLNT_E_BUFFER_ERROR));
    CHECK(!deviceWentAway(E_OUTOFMEMORY));
}
