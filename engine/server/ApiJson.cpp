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

#include "ApiJson.hpp"

#include <windows.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstring>
#include <cwchar>
#include <filesystem>
#include <limits>
#include <stdexcept>

namespace anniaudio::core::api {

nlohmann::json toJson(const InputSnapshot& in)
{
    nlohmann::json j;
    j["id"] = in.id;
    j["name"] = in.name;
    j["type"] = in.type;
    j["source"] = in.source;
    j["denoise"] = in.denoise;
    j["volume"] = in.volume;
    j["muted"] = in.muted;
    j["eqPreset"] = in.eqPreset;
    j["spatial"] = in.spatial;
    j["azimuth"] = in.azimuth;
    j["elevation"] = in.elevation;
    j["hrtfPath"] = in.hrtfPath;
    j["peak"] = in.peak;
    j["rms"] = in.rms;
    j["captureMs"] = in.captureMs;
    j["periodMs"] = in.periodMs;
    j["status"] = in.status;
    j["error"] = in.error;
    j["pid"] = in.pid;
    return j;
}

nlohmann::json toJson(const GroupSnapshot& g)
{
    nlohmann::json j;
    j["id"] = g.id;
    j["name"] = g.name;
    j["color"] = g.color;
    j["inputIds"] = g.inputIds;
    j["outputIds"] = g.outputIds;
    j["outputGains"] = g.outputGains;
    j["volume"] = g.volume;
    j["muted"] = g.muted;
    j["peak"] = g.peak;
    j["rms"] = g.rms;
    j["knobIndex"] = g.knobIndex.has_value() ? nlohmann::json(*g.knobIndex) : nlohmann::json(nullptr);
    return j;
}

nlohmann::json toJson(const SoundTestResult& r)
{
    nlohmann::json j;
    j["ok"] = r.ok;
    if (!r.ok) j["error"] = r.error;
    j["output"] = r.output;
    j["input"] = r.input;
    j["afterWindowsMs"] = r.afterWindowsMs;
    j["queueMs"] = r.queueMs;
    j["pathMs"] = r.pathMs;
    j["spreadMs"] = r.spreadMs;
    j["heard"] = r.heard;
    j["repeats"] = AudioMixerMatrix::kSoundTestRepeats;
    j["snr"] = r.snr;
    j["at"] = r.at;
    return j;
}

nlohmann::json toJson(const OutputSnapshot& o)
{
    nlohmann::json j;
    j["name"] = o.name;
    j["master"] = o.master;
    j["muted"] = o.muted;
    j["windowsVolume"] = o.windowsVolume;
    j["windowsVolumeActive"] = o.windowsVolumeActive;
    j["latencyMs"] = o.latencyMs;
    j["bufferMs"] = o.bufferMs;
    j["sourceMs"] = o.sourceMs;
    j["driftPpm"] = o.driftPpm;
    j["pathMs"] = o.pathMs;
    j["periodMs"] = o.periodMs;
    j["shortPeriod"] = o.shortPeriod;
    j["glitches"] = o.glitches;
    j["underruns"] = o.underruns;
    j["soundTest"] = o.hasSoundTest ? toJson(o.soundTest) : nlohmann::json(nullptr);
    j["groupIds"] = o.groupIds;
    j["mixingGroups"] = o.mixingGroups;
    j["masterPeak"] = o.masterPeak;
    j["masterRms"] = o.masterRms;
    j["status"] = o.status;
    j["error"] = o.error;
    j["device"] = o.device;
    return j;
}

nlohmann::json toJson(const EndpointInfo& e)
{
    nlohmann::json j;
    j["id"] = e.id;
    j["name"] = e.name;
    j["isRender"] = e.isRender;
    j["isDefault"] = e.isDefault;
    j["isAnniAudio"] = e.isAnniAudio;
    j["formFactor"] = e.formFactor;
    j["bus"] = e.enumerator;
    // Whether the automatic output may play on it (output_follow.hpp).
    j["canFollow"] = e.isRender && canFollow({ e.name, e.formFactor, e.enumerator });
    return j;
}

nlohmann::json toJson(const ApplicationInfo& a)
{
    nlohmann::json j;
    j["processId"] = a.processId;
    j["name"] = a.name;
    j["displayName"] = a.displayName;
    j["windowTitle"] = a.windowTitle;
    j["endpoint"] = a.endpoint;
    j["isInput"] = a.isInput;
    j["isActive"] = a.isActive;
    j["isMuted"] = a.isMuted;
    j["volume"] = a.volume;
    j["isSystem"] = a.isSystem;
    return j;
}

nlohmann::json stateJson(AudioMixerMatrix& matrix)
{
    auto snap = matrix.snapshot();
    nlohmann::json j;
    j["running"] = snap.running;
    j["controlPort"] = snap.controlPort;
    j["inputs"] = nlohmann::json::array();
    j["groups"] = nlohmann::json::array();
    j["outputs"] = nlohmann::json::array();
    for (const auto& in : snap.inputs) j["inputs"].push_back(toJson(in));
    for (const auto& g : snap.groups) j["groups"].push_back(toJson(g));
    for (const auto& o : snap.outputs) j["outputs"].push_back(toJson(o));
    j["singleCable"] = {
        { "device", snap.singleCable.device },      { "defaultGroup", snap.singleCable.defaultGroup },
        { "enabled", snap.singleCable.enabled() },  { "keepDefault", snap.singleCable.keepDefault },
        { "keeper", keeperStateName(snap.keeper) }, { "tookBack", snap.keeperTookBack }
    };
    j["micPath"] = { { "group", snap.micPath.group },
                     { "output", snap.micPath.output },
                     { "capture", snap.micPath.capture },
                     { "enabled", snap.micPath.enabled() } };
    j["autoOutput"] = { { "name", kAutoOutputName },
                        { "device", snap.autoOutputDevice },
                        { "order", snap.autoOutputOrder } };
    return j;
}

nlohmann::json parseBody(const std::string& body)
{
    constexpr int kMaxDepth = 32;
    return nlohmann::json::parse(body, [](int depth, nlohmann::json::parse_event_t, nlohmann::json&) {
        if (depth > kMaxDepth) throw std::invalid_argument("JSON nested too deeply");
        return true;
    });
}

bool readBody(const httplib::Request& req, nlohmann::json& body, httplib::Response& res)
{
    try {
        body = parseBody(req.body);
        return true;
    } catch (const std::exception&) {
        sendError(res, 400, "invalid JSON body");
        return false;
    }
}

bool checkObject(const nlohmann::json& body, httplib::Response& res)
{
    if (!body.is_object()) sendError(res, 400, "body must be a JSON object");
    return body.is_object();
}

std::string jsonText(const nlohmann::json& j)
{
    return j.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace);
}

void sendJson(httplib::Response& res, const nlohmann::json& j, int status)
{
    res.status = status;
    res.set_content(jsonText(j), "application/json");
}

void sendError(httplib::Response& res, int status, const std::string& message)
{
    sendJson(res, nlohmann::json{ { "error", message } }, status);
}

namespace {
// "CON", "NUL", "COM1" and a few more: which of them are devices and not files, and
// with which extensions, depends on the Windows version (Windows 11 allows "aux.json").
// So Windows is asked: it puts \\.\ in front of a device.
bool isDeviceName(const std::wstring& fileName)
{
    const std::wstring path = L"C:\\x\\" + fileName;
    wchar_t full[512];
    const DWORD n = GetFullPathNameW(path.c_str(), static_cast<DWORD>(std::size(full)), full, nullptr);
    return n >= std::size(full) || std::wcsncmp(full, L"\\\\.\\", 4) == 0;
}
} // namespace

bool isSafePresetPath(const std::string& path)
{
    // Long before Windows' own limit for a whole path.
    if (path.empty() || path.size() > 200) return false;
    // Not allowed in file names; "name:part" would even write a hidden part.
    for (const char c : path)
        if (static_cast<unsigned char>(c) < 32 || std::strchr("<>:\"|?*", c)) return false;

    namespace fs = std::filesystem;
    fs::path p = utf8Path(path);

    // Reject absolute paths, Windows drive-relative paths (e.g. C:foo), and any
    // path whose normalized form still contains a parent-directory component.
    if (p.is_absolute()) return false;
    if (path.size() > 2 && path[1] == ':') return false;

    const std::string norm = wideToUtf8(p.lexically_normal().c_str());
    if (norm.empty()) return false;
    if (norm.find("..") != std::string::npos) return false;
    if (norm[0] == '/' || norm[0] == '\\') return false;

    if (!p.has_extension()) p += L".json"; // as the preset gets it
    return std::none_of(p.begin(), p.end(),
                        [](const fs::path& part) { return isDeviceName(part.wstring()); });
}

// Scene names become file names; keep them to a boring safe alphabet.
bool isSafeSceneName(const std::string& name)
{
    if (name.empty() || name.size() > 64) return false;
    for (char c : name) {
        bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == ' ' ||
                  c == '-' || c == '_';
        if (!ok) return false;
    }
    return !isDeviceName(utf8ToWide(name + ".json"));
}

nlohmann::json toJson(const anniaudio::log::Entry& e)
{
    return nlohmann::json{ { "seq", e.seq },
                           { "time", e.timeMs },
                           { "level", anniaudio::log::levelName(e.level) },
                           { "component", e.component },
                           { "message", e.message } };
}

// Request-body validation. Each helper returns false after sending a 400 that
// names the offending field, so handlers can simply `return` on failure.

bool checkType(const nlohmann::json& body, const char* key, nlohmann::json::value_t want,
               const char* wantName, httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& v = body[key];
    bool ok = (want == nlohmann::json::value_t::number_float) ? v.is_number() : v.type() == want;
    if (!ok) {
        sendError(res, 400, std::string("'") + key + "' must be " + wantName);
        return false;
    }
    return true;
}

bool checkString(const nlohmann::json& b, const char* k, httplib::Response& r)
{
    return checkType(b, k, nlohmann::json::value_t::string, "a string", r);
}
bool sameName(const std::string& a, const std::string& b)
{
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i) {
        if (std::tolower(static_cast<unsigned char>(a[i])) != std::tolower(static_cast<unsigned char>(b[i])))
            return false;
    }
    return true;
}

bool checkBool(const nlohmann::json& b, const char* k, httplib::Response& r)
{
    return checkType(b, k, nlohmann::json::value_t::boolean, "true or false", r);
}
// Degrees. Without a limit a huge number became infinity, was saved as null, and
// the next start skipped the whole input.
bool checkAngle(const nlohmann::json& b, const char* k, httplib::Response& r)
{
    if (!b.contains(k)) return true;
    if (b[k].is_number() && std::abs(b[k].get<double>()) <= 360.0) return true;
    sendError(r, 400, std::string("'") + k + "' must be a number from -360 to 360");
    return false;
}

// Percent value in [0, maxPct].
bool checkPercent(const nlohmann::json& body, const char* key, float maxPct, httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& v = body[key];
    if (!v.is_number() || !std::isfinite(v.get<double>()) || v.get<double>() < 0.0 ||
        v.get<double>() > maxPct) {
        char msg[96];
        std::snprintf(msg, sizeof(msg), "'%s' must be a number from 0 to %.0f", key, maxPct);
        sendError(res, 400, msg);
        return false;
    }
    return true;
}

bool isValidApplicationSource(const std::string& source)
{
    if (source.empty()) return false;
    if (std::all_of(source.begin(), source.end(), [](char c) { return c >= '0' && c <= '9'; })) return true;
    if (source.find_first_of("\\/:*?\"<>|") != std::string::npos) return false;
    if (source.size() <= 4) return false;
    std::string ext = source.substr(source.size() - 4);
    for (auto& c : ext) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return ext == ".exe";
}

bool checkInputFields(const nlohmann::json& body, httplib::Response& res)
{
    if (!checkString(body, "name", res) || !checkString(body, "type", res) ||
        !checkString(body, "source", res) || !checkBool(body, "denoise", res) ||
        !checkString(body, "eqPreset", res) || !checkBool(body, "spatial", res) ||
        !checkAngle(body, "azimuth", res) || !checkAngle(body, "elevation", res) ||
        !checkString(body, "hrtfPath", res) || !checkBool(body, "muted", res) ||
        !checkPercent(body, "volume", kMaxInputPct, res))
        return false;
    if (body.contains("type")) {
        const auto t = body["type"].get<std::string>();
        if (t != "device" && t != "application") {
            sendError(res, 400, "'type' must be \"device\" or \"application\"");
            return false;
        }
    }
    if (body.contains("eqPreset")) {
        const auto e = body["eqPreset"].get<std::string>();
        if (!e.empty() && e != "voice") {
            sendError(res, 400, "'eqPreset' must be \"\" or \"voice\"");
            return false;
        }
    }
    return true;
}

// All ids in body[key] must be existing inputs.
bool checkInputIds(const nlohmann::json& body, const char* key, const MixerStateSnapshot& snap,
                   httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& arr = body[key];
    if (!arr.is_array()) {
        sendError(res, 400, std::string("'") + key + "' must be an array");
        return false;
    }
    for (const auto& v : arr) {
        if (!v.is_number_unsigned()) {
            sendError(res, 400, std::string("'") + key + "' must contain input ids");
            return false;
        }
        auto id = v.get<uint64_t>();
        bool found = std::any_of(snap.inputs.begin(), snap.inputs.end(),
                                 [&](const InputSnapshot& in) { return in.id == id; });
        if (!found) {
            sendError(res, 404, "input " + std::to_string(id) + " not found");
            return false;
        }
    }
    return true;
}

bool checkStringArray(const nlohmann::json& body, const char* key, httplib::Response& res)
{
    if (!body.contains(key)) return true;
    const auto& arr = body[key];
    bool ok = arr.is_array() &&
              std::all_of(arr.begin(), arr.end(), [](const nlohmann::json& v) { return v.is_string(); });
    if (!ok) sendError(res, 400, std::string("'") + key + "' must be an array of strings");
    return ok;
}

bool checkGroupFields(const nlohmann::json& body, const MixerStateSnapshot& snap, httplib::Response& res)
{
    if (!checkString(body, "name", res) || !checkString(body, "color", res) ||
        !checkBool(body, "muted", res) || !checkPercent(body, "volume", kMaxGroupVolumePct, res) ||
        !checkInputIds(body, "inputIds", snap, res) || !checkStringArray(body, "outputIds", res))
        return false;
    // Per-group cables were removed in 0.13.3; an empty one (what an older
    // client sends for "none") is harmless and ignored.
    if (body.contains("cable") && !(body["cable"].is_string() && body["cable"].get<std::string>().empty())) {
        sendError(res, 400,
                  "'cable' was removed in 0.13.3: apps join groups through single-cable mode, "
                  "and a group plays into a cable as an output (outputIds)");
        return false;
    }
    if (body.contains("outputIds")) {
        // Every output the mixer knows, offline ones included (unplugged).
        for (const auto& v : body["outputIds"]) {
            const auto name = v.get<std::string>();
            const bool known = std::any_of(snap.outputs.begin(), snap.outputs.end(),
                                           [&](const OutputSnapshot& o) { return o.name == name; });
            if (!known) {
                sendError(res, 400, "unknown output '" + name + "' (add it with POST /api/outputs first)");
                return false;
            }
        }
    }
    if (body.contains("outputGains")) {
        const auto& g = body["outputGains"];
        if (!g.is_object()) {
            sendError(res, 400, "'outputGains' must be an object");
            return false;
        }
        for (const auto& kv : g.items()) {
            nlohmann::json one{ { kv.key(), kv.value() } };
            if (!checkPercent(one, kv.key().c_str(), kMaxSendGainPct, res)) return false;
        }
    }
    if (body.contains("knobIndex") && !body["knobIndex"].is_null()) {
        const auto& k = body["knobIndex"];
        constexpr int64_t most = std::numeric_limits<int>::max();
        const bool fits = k.is_number_unsigned() ? k.get<uint64_t>() <= static_cast<uint64_t>(most)
                                                 : k.is_number_integer() && k.get<int64_t>() >= -most;
        if (!fits) {
            sendError(res, 400, "knobIndex must be an integer or null");
            return false;
        }
    }
    return true;
}

} // namespace anniaudio::core::api
