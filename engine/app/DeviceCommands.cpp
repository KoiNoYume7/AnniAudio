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

// Device subcommands: list endpoints, set the default device.

#include "Commands.hpp"

#include "audio_utils.hpp"

#include <windows.h>
#include <mmdeviceapi.h>
#include <propidl.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wrl/client.h>

#include <cctype>
#include <cstdio>
#include <string>

using Microsoft::WRL::ComPtr;
using namespace anniaudio::core;

namespace anniaudio::app {

int runList()
{
    EnsureComInitializedOnThisThread();

    ComPtr<IMMDeviceEnumerator> enumerator;
    HRESULT hr = createDeviceEnumerator(enumerator);
    if (FAILED(hr) || !enumerator) {
        std::fprintf(stderr, "[list] Failed to create device enumerator: 0x%08X\n", (unsigned)hr);
        return 1;
    }

    auto endpoints = enumEndpoints(enumerator.Get());

    std::printf("\n%-4s %-8s %-12s %-30s  %s\n", "#", "Flow", "Type", "Name", "Device ID (truncated)");
    std::printf("--------------------------------------------------------------------------------\n");

    int idx = 0;
    for (const auto& ep : endpoints) {
        const char* flow = ep.isRender ? "RENDER" : "CAPTURE";
        const char* type = ep.isAnniAudio ? "[CABLE]" : "[sys]";
        const char* def = ep.isDefault ? " (default)" : "";
        std::printf("%-4d %-8s %-12s %-30s%s\n  %s\n\n", idx++, flow, type, (ep.name + def).c_str(),
                    "", // spacer
                    ep.id.c_str());
    }
    std::printf("Found %d endpoint(s)\n", idx);
    return 0;
}

int runDefault(const std::string& hint)
{
    HRESULT hr = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    if (FAILED(hr)) {
        std::fprintf(stderr, "[default] CoInitializeEx failed: 0x%08X\n", (unsigned)hr);
        return 2;
    }

    ComPtr<IMMDeviceEnumerator> enumerator;
    hr = createDeviceEnumerator(enumerator);
    if (FAILED(hr) || !enumerator) {
        std::fprintf(stderr, "[default] Failed to create device enumerator: 0x%08X\n", (unsigned)hr);
        CoUninitialize();
        return 2;
    }

    auto endpoints = enumEndpoints(enumerator.Get());
    const EndpointInfo* target = nullptr;
    for (const auto& ep : endpoints) {
        if (!ep.isRender) continue;
        if (ep.name.empty() || hint.empty()) continue;
        auto it = std::search(ep.name.begin(), ep.name.end(), hint.begin(), hint.end(), [](char a, char b) {
            return std::tolower((unsigned char)a) == std::tolower((unsigned char)b);
        });
        if (it != ep.name.end()) {
            target = &ep;
            break;
        }
    }

    if (!target) {
        std::fprintf(stderr, "[default] No render endpoint matches \"%s\"\n", hint.c_str());
        CoUninitialize();
        return 2;
    }

    std::string error;
    if (!setDefaultEndpoint(target->id, &error)) {
        std::fprintf(stderr, "[default] %s\n", error.c_str());
        CoUninitialize();
        return 3;
    }

    std::printf("[default] Default playback set to: %s\n", target->name.c_str());
    enumerator.Reset(); // release COM objects before tearing down the apartment
    CoUninitialize();
    return 0;
}

} // namespace anniaudio::app
