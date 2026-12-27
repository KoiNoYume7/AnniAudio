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

#include "LevelProbe.hpp"

#include <atomic>
#include <cmath>
#include <cstring>
#include <thread>

#include "audio_utils.hpp"
#include "log.hpp"

namespace anniaudio::core {

class LevelProbe::Impl {
public:
    ~Impl() { stop(); }

    bool start(const std::string& device, std::string* error)
    {
        stop();
        device_ = device;
        auto fail = [&](const std::string& why) {
            if (error) *error = why;
            release();
            return false;
        };
        EnsureComInitializedOnThisThread();
        ComPtr<IMMDeviceEnumerator> enumerator;
        HRESULT hr =
            CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&enumerator));
        if (FAILED(hr)) return fail("cannot enumerate devices");
        auto dev = findDevice(enumerator.Get(), eCapture, device);
        if (!dev) return fail("'" + device + "' is not connected");
        hr = dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                           reinterpret_cast<void**>(client_.GetAddressOf()));
        if (FAILED(hr) || !client_) return fail("cannot open '" + device + "'");

        // 48 kHz stereo float, converted by WASAPI from whatever the device has.
        WAVEFORMATEXTENSIBLE wfex;
        initProcessLoopbackFormat(wfex);
        channels_ = wfex.Format.nChannels;
        hr = client_->Initialize(AUDCLNT_SHAREMODE_SHARED,
                                 AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
                                 1000000 /* 100 ms */, 0, reinterpret_cast<WAVEFORMATEX*>(&wfex), nullptr);
        if (FAILED(hr)) return fail("cannot read '" + device + "' (device busy?)");
        event_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
        stopEvent_ = CreateEvent(nullptr, TRUE, FALSE, nullptr);
        if (!event_ || !stopEvent_ || FAILED(client_->SetEventHandle(event_)) ||
            FAILED(client_->GetService(IID_PPV_ARGS(&capture_))) || FAILED(client_->Start()))
            return fail("cannot start reading '" + device + "'");
        hold_.reset();
        running_.store(true);
        thread_ = std::thread([this] {
            log::nameThisThread(L"mic check");
            run();
        });
        ANNI_LOGD("probe", "checking the level of '%s'", device.c_str());
        return true;
    }

    void stop()
    {
        if (thread_.joinable()) {
            SetEvent(stopEvent_);
            thread_.join();
        }
        running_.store(false);
        if (client_) client_->Stop();
        release();
    }

    const std::string& device() const { return device_; }
    bool running() const { return running_.load(); }
    float peak() const { return running_.load() ? hold_.get() : 0.0f; }

private:
    void run()
    {
        EnsureComInitializedOnThisThread();
        HANDLE handles[2] = { stopEvent_, event_ };
        while (true) {
            const DWORD wait = WaitForMultipleObjects(2, handles, FALSE, 500);
            if (wait == WAIT_OBJECT_0) break;
            UINT32 frames = 0;
            HRESULT hr = capture_->GetNextPacketSize(&frames);
            while (SUCCEEDED(hr) && frames > 0) {
                BYTE* data = nullptr;
                DWORD flags = 0;
                hr = capture_->GetBuffer(&data, &frames, &flags, nullptr, nullptr);
                if (FAILED(hr)) break;
                float peak = 0.0f;
                if (!(flags & AUDCLNT_BUFFERFLAGS_SILENT) && data) {
                    const auto* f = reinterpret_cast<const float*>(data);
                    for (size_t i = 0; i < static_cast<size_t>(frames) * channels_; ++i)
                        peak = std::max(peak, std::fabs(f[i]));
                }
                hold_.update(peak);
                capture_->ReleaseBuffer(frames);
                hr = capture_->GetNextPacketSize(&frames);
            }
            if (FAILED(hr)) {
                ANNI_LOGD("probe", "'%s' went away (0x%08X)", device_.c_str(), (unsigned)hr);
                break;
            }
            if (wait == WAIT_TIMEOUT) hold_.update(0.0f); // no packets: silence
        }
        running_.store(false);
    }

    void release()
    {
        capture_.Reset();
        client_.Reset();
        if (event_) CloseHandle(event_);
        if (stopEvent_) CloseHandle(stopEvent_);
        event_ = stopEvent_ = nullptr;
    }

    std::string device_;
    ComPtr<IAudioClient> client_;
    ComPtr<IAudioCaptureClient> capture_;
    HANDLE event_ = nullptr;
    HANDLE stopEvent_ = nullptr;
    uint32_t channels_ = 2;
    std::thread thread_;
    std::atomic<bool> running_{ false };
    PeakHold hold_;
};

const char* classifyMicSignal(bool probing, float sent, float received)
{
    constexpr float kQuiet = 0.003f;   // about -50 dBFS
    constexpr float kMinRatio = 0.05f; // -26 dB
    constexpr float kFloor = 0.0005f;
    if (!probing) return "unknown";
    if (sent < kQuiet) return "quiet";
    if (received >= sent * kMinRatio && received >= kFloor) return "ok";
    return "missing";
}

LevelProbe::LevelProbe() : p(std::make_unique<Impl>()) {}
LevelProbe::~LevelProbe() = default;
bool LevelProbe::start(const std::string& device, std::string* error)
{
    return p->start(device, error);
}
void LevelProbe::stop()
{
    p->stop();
}
const std::string& LevelProbe::device() const
{
    return p->device();
}
bool LevelProbe::running() const
{
    return p->running();
}
float LevelProbe::peak() const
{
    return p->peak();
}

} // namespace anniaudio::core
