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

// The control API's port as a config file has it.

#pragma once

#include <cstdint>
#include <stdexcept>

#include <nlohmann/json.hpp>

namespace anniaudio::core {

// `fallback` when the config names none. Throws for anything that is not a port:
// 65536 used to become 0, which switches the control API off.
inline uint16_t configPort(const nlohmann::json& config, uint16_t fallback)
{
    const auto it = config.find("controlPort");
    if (it == config.end()) return fallback;
    // A negative number is not unsigned; get<uint64_t>() would turn it into a large one.
    const bool negative = it->is_number_integer() && !it->is_number_unsigned() && it->get<int64_t>() < 0;
    if (!it->is_number_integer() || negative || it->get<uint64_t>() > UINT16_MAX)
        throw std::out_of_range("it must be a whole number from 0 to 65535");
    return it->get<uint16_t>();
}

} // namespace anniaudio::core
