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

// Test helper: opens a shared-mode render stream on one output device and
// writes silence to it for a while, so the device shows an *active* audio
// session for this process. It never writes a non-zero sample.
//
//   anniaudio-silent-player <exact device name> <seconds>

#include "audio_utils.hpp"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <thread>

using namespace anniaudio::core;

int main(int argc, char** argv)
{
    if (argc != 3) {
        std::fprintf(stderr, "usage: anniaudio-silent-player <device name> <seconds>\n");
        return 2;
    }
    const std::string name = argv[1];
    const int seconds = std::atoi(argv[2]);
    EnsureComInitializedOnThisThread();

    ComPtr<IMMDeviceEnumerator> en;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&en))))
        return 3;
    std::string id;
    for (const auto& e : enumEndpoints(en.Get())) {
        if (e.isRender && e.name == name) id = e.id;
    }
    ComPtr<IMMDevice> dev;
    if (id.empty() || FAILED(en->GetDevice(utf8ToWide(id).c_str(), &dev))) {
        std::fprintf(stderr, "no output device named '%s'\n", name.c_str());
        return 3;
    }
    ComPtr<IAudioClient> client;
    if (FAILED(dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, &client))) return 4;
    WAVEFORMATEX* mix = nullptr;
    if (FAILED(client->GetMixFormat(&mix))) return 4;
    const HRESULT hr = client->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, 1000000 /* 100 ms */, 0, mix, nullptr);
    CoTaskMemFree(mix);
    if (FAILED(hr)) return 4;
    ComPtr<IAudioRenderClient> render;
    if (FAILED(client->GetService(IID_PPV_ARGS(&render)))) return 4;
    UINT32 frames = 0;
    client->GetBufferSize(&frames);
    auto fill = [&] {
        UINT32 padding = 0;
        if (FAILED(client->GetCurrentPadding(&padding))) return;
        const UINT32 n = frames - padding;
        BYTE* data = nullptr;
        if (n && SUCCEEDED(render->GetBuffer(n, &data))) render->ReleaseBuffer(n, AUDCLNT_BUFFERFLAGS_SILENT);
    };
    fill();
    client->Start();
    const auto end = std::chrono::steady_clock::now() + std::chrono::seconds(seconds);
    while (std::chrono::steady_clock::now() < end) {
        std::this_thread::sleep_for(std::chrono::milliseconds(20));
        fill();
    }
    client->Stop();
    return 0;
}
