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

// Runs every registered unit test. Usage: anniaudio-unit-tests [filter]
// (a test runs when its name contains the filter). Exit code 0 = all passed.

#include "UnitTest.hpp"

#include <cstring>
#include <exception>

int main(int argc, char* argv[])
{
    using namespace anniaudio::unit;
    const char* filter = argc > 1 ? argv[1] : nullptr;
    int run = 0;
    int failedTests = 0;
    for (const auto& t : registry()) {
        if (filter && !std::strstr(t.name, filter)) continue;
        ++run;
        const int before = failures();
        try {
            t.fn();
        } catch (const RequireFailed&) {
        } catch (const std::exception& e) {
            ++failures();
            std::fprintf(stderr, "  unexpected exception: %s\n", e.what());
        }
        const bool ok = failures() == before;
        if (!ok) ++failedTests;
        std::printf("[%s] %s\n", ok ? "pass" : "FAIL", t.name);
    }
    std::printf("\n%d test(s), %d failed\n", run, failedTests);
    return failedTests == 0 && run > 0 ? 0 : 1;
}
