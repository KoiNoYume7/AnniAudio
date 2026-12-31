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

// JSON conversion and request-validation helpers shared by the control API
// route files. Validation helpers send a 400 naming the offending field and
// return false, so a handler can simply `return` on failure.

#pragma once

#include "AudioMixerMatrix.hpp"
#include "audio_utils.hpp"
#include "log.hpp"

#include <algorithm>
#include <cstdint>
#include <limits>
#include <optional>
#include <string>
#include <vector>

#include <httplib/httplib.h>
#include <nlohmann/json.hpp>

namespace anniaudio::core::api {

nlohmann::json toJson(const InputSnapshot& in);
nlohmann::json toJson(const GroupSnapshot& g);
nlohmann::json toJson(const OutputSnapshot& o);
nlohmann::json toJson(const SoundTestResult& r);
nlohmann::json toJson(const EndpointInfo& e);
nlohmann::json toJson(const ApplicationInfo& a);
nlohmann::json toJson(const anniaudio::log::Entry& e);
nlohmann::json stateJson(AudioMixerMatrix& matrix);

// A request's body. Throws when it is not JSON or is nested deeper than anything
// the API takes: copying such a value would use up the thread's stack.
nlohmann::json parseBody(const std::string& body);
// The same for a route: false, after a 400, when it is not JSON.
bool readBody(const httplib::Request& req, nlohmann::json& body, httplib::Response& res);
bool checkObject(const nlohmann::json& body, httplib::Response& res);
// JSON as the API sends it: bytes that are not UTF-8 become a replacement
// character. dump() alone throws on them, and texts from outside (a request's
// path, Windows' error messages) can hold any.
std::string jsonText(const nlohmann::json& j);
void sendJson(httplib::Response& res, const nlohmann::json& j, int status = 200);
void sendError(httplib::Response& res, int status, const std::string& message);

// Relative path inside the working directory, with no ".." segments.
bool isSafePresetPath(const std::string& path);
// Scene names become file names; keep them to a boring safe alphabet.
bool isSafeSceneName(const std::string& name);
// An application input's source: a process ID ("1234") or a bare executable
// name ("spotify.exe"), never a path.
bool isValidApplicationSource(const std::string& source);

bool checkType(const nlohmann::json& body, const char* key, nlohmann::json::value_t want,
               const char* wantName, httplib::Response& res);
bool checkString(const nlohmann::json& b, const char* k, httplib::Response& r);
bool checkBool(const nlohmann::json& b, const char* k, httplib::Response& r);

// Device and group names compare case-insensitively (ASCII).
bool sameName(const std::string& a, const std::string& b);
bool checkAngle(const nlohmann::json& b, const char* k, httplib::Response& r);
// Percent value in [0, maxPct].
bool checkPercent(const nlohmann::json& body, const char* key, float maxPct, httplib::Response& res);
bool checkInputFields(const nlohmann::json& body, httplib::Response& res);
// All ids in body[key] must be existing inputs.
bool checkInputIds(const nlohmann::json& body, const char* key, const MixerStateSnapshot& snap,
                   httplib::Response& res);
bool checkStringArray(const nlohmann::json& body, const char* key, httplib::Response& res);
bool checkGroupFields(const nlohmann::json& body, const MixerStateSnapshot& snap, httplib::Response& res);

// The input or group with this id; nullptr when there is none.
template <typename T> const T* byId(const std::vector<T>& list, uint32_t id)
{
    const auto it = std::find_if(list.begin(), list.end(), [&](const T& x) { return x.id == id; });
    return it == list.end() ? nullptr : &*it;
}

// Parses a numeric id from a route capture; sends 400 on failure.
template <typename T>
bool parseRouteId(const std::string& s, T& out, const char* label, httplib::Response& res)
{
    try {
        size_t pos = 0;
        unsigned long long v = std::stoull(s, &pos);
        if (pos != s.size() || v > std::numeric_limits<T>::max()) {
            sendError(res, 400, std::string("invalid ") + label);
            return false;
        }
        out = static_cast<T>(v);
        return true;
    } catch (const std::exception&) {
        sendError(res, 400, std::string("invalid ") + label);
        return false;
    }
}

} // namespace anniaudio::core::api
