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

// A minimal unit-test harness: TEST_CASE registers a function, CHECK and
// REQUIRE record failures with file and line. Kept in-tree so the engine has
// no test-framework dependency to download or update.

#pragma once

#include <cmath>
#include <cstdio>
#include <functional>
#include <string>
#include <vector>

namespace anniaudio::unit {

struct TestCase {
    const char* name;
    std::function<void()> fn;
};

inline std::vector<TestCase>& registry()
{
    static std::vector<TestCase> tests;
    return tests;
}

struct Registrar {
    Registrar(const char* name, std::function<void()> fn) { registry().push_back({ name, std::move(fn) }); }
};

struct RequireFailed {};

inline int& failures()
{
    static int count = 0;
    return count;
}

inline void fail(const char* file, int line, const char* expr)
{
    ++failures();
    std::fprintf(stderr, "  %s:%d: CHECK(%s) failed\n", file, line, expr);
}

inline bool near(double a, double b, double eps)
{
    return std::fabs(a - b) <= eps;
}

} // namespace anniaudio::unit

#define ANNI_CAT2(a, b) a##b
#define ANNI_CAT(a, b) ANNI_CAT2(a, b)

#define TEST_CASE(name)                                                                                      \
    static void ANNI_CAT(anni_test_, __LINE__)();                                                            \
    static ::anniaudio::unit::Registrar ANNI_CAT(anni_reg_, __LINE__)(name, ANNI_CAT(anni_test_, __LINE__)); \
    static void ANNI_CAT(anni_test_, __LINE__)()

#define CHECK(expr)                                                                                          \
    do {                                                                                                     \
        if (!(expr)) ::anniaudio::unit::fail(__FILE__, __LINE__, #expr);                                     \
    } while (0)

#define REQUIRE(expr)                                                                                        \
    do {                                                                                                     \
        if (!(expr)) {                                                                                       \
            ::anniaudio::unit::fail(__FILE__, __LINE__, #expr);                                              \
            throw ::anniaudio::unit::RequireFailed{};                                                        \
        }                                                                                                    \
    } while (0)
