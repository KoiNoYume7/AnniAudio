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

#include "single_cable.hpp"
#include "process_utils.hpp"

#include <algorithm>
#include <nlohmann/json.hpp>

namespace anniaudio::core {

namespace {

bool equalsNoCase(const std::string& a, const std::string& b)
{
    return lowerAscii(a) == lowerAscii(b);
}

bool globMatchLower(const char* p, const char* t)
{
    // Iterative match with backtracking to the last '*'.
    const char* star = nullptr;
    const char* resume = nullptr;
    while (*t) {
        if (*p == '?' || (*p && *p != '*' && *p == *t)) {
            ++p;
            ++t;
        } else if (*p == '*') {
            star = p++;
            resume = t;
        } else if (star) {
            p = star + 1;
            t = ++resume;
        } else {
            return false;
        }
    }
    while (*p == '*') ++p;
    return *p == '\0';
}

} // namespace

bool globMatch(const std::string& pattern, const std::string& text)
{
    const std::string p = lowerAscii(pattern);
    const std::string t = lowerAscii(text);
    return globMatchLower(p.c_str(), t.c_str());
}

std::optional<std::string> AppRules::groupFor(const std::string& exe) const
{
    for (const auto& [pattern, group] : rules) {
        if (globMatch(pattern, exe)) return group;
    }
    return std::nullopt;
}

bool AppRules::ignored(const std::string& exe) const
{
    const std::string e = lowerAscii(exe);
    return std::find(ignore.begin(), ignore.end(), e) != ignore.end();
}

AppRules parseAppRules(const std::string& text)
{
    AppRules r;
    const auto j = nlohmann::json::parse(text, nullptr, false);
    if (!j.is_object()) return r;
    if (j.contains("rules") && j["rules"].is_array()) {
        for (const auto& rule : j["rules"]) {
            // Edited by hand: a field of another type must not throw here.
            auto field = [&rule](const char* key) {
                return rule.contains(key) && rule[key].is_string() ? rule[key].get<std::string>() : "";
            };
            if (!rule.is_object()) continue;
            const std::string match = field("match");
            const std::string group = field("group");
            if (!match.empty() && !group.empty()) r.rules.emplace_back(lowerAscii(match), group);
        }
    }
    if (j.contains("ignore") && j["ignore"].is_array()) {
        for (const auto& x : j["ignore"]) {
            if (x.is_string()) r.ignore.push_back(lowerAscii(x.get<std::string>()));
        }
    }
    return r;
}

AssignmentPlan planAssignments(const std::vector<ApplicationInfo>& sessions, const std::string& cable,
                               uint32_t selfPid, const std::set<std::string>& followed, const AppRules& rules,
                               const std::string& defaultGroup, const std::vector<std::string>& groups)
{
    AssignmentPlan plan;
    std::set<std::string> seen;
    auto groupNamed = [&](const std::string& name) -> std::optional<std::string> {
        for (const auto& g : groups) {
            if (equalsNoCase(g, name)) return g;
        }
        return std::nullopt;
    };
    for (const auto& s : sessions) {
        if (s.isInput || s.isSystem || s.processId == 0 || s.processId == selfPid) continue;
        if (!s.isActive || !equalsNoCase(s.endpoint, cable)) continue;
        const std::string exe = lowerAscii(s.name);
        if (!isExecutableName(exe) || followed.count(exe) || !seen.insert(exe).second) continue;
        // AnniAudio's own programs: another mixer (a mic path or a test mixer
        // writing to this cable) or a test helper. Never an app to mix.
        if (exe.rfind("anniaudio-", 0) == 0) continue;
        CableApp app{ s.name, {}, {} };
        if (rules.ignored(exe)) {
            app.reason = "ignored by the app rules";
            plan.unassigned.push_back(app);
            continue;
        }
        const auto wanted = rules.groupFor(exe);
        const std::string name = wanted ? *wanted : defaultGroup;
        if (name.empty()) {
            app.reason = "no rule matches and there is no default group";
            plan.unassigned.push_back(app);
            continue;
        }
        if (auto g = groupNamed(name)) {
            app.group = *g;
            plan.assign.push_back(app);
        } else {
            app.group = name;
            app.reason = "group '" + name + "' does not exist";
            plan.unassigned.push_back(app);
        }
    }
    return plan;
}

} // namespace anniaudio::core
