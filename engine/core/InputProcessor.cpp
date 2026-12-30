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

#include "InputProcessor.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdarg>
#include <cstring>
#include <string>
#include <thread>

#include "eq.hpp"
#include "log.hpp"
#include "noise_suppressor.hpp"
#include "process_utils.hpp"
#include "spatializer.hpp"

#include <windows.h>
#include <avrt.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>

#pragma comment(lib, "mmdevapi.lib")
#pragma comment(lib, "avrt.lib")

namespace anniaudio::core {

namespace {

constexpr UINT64 kDefaultBuffer100Ns = 2000000; // 200 ms shared buffer
constexpr float kSpatialSpreadDeg = 30.0f;

struct CompBand {
    anniaudio::dsp::FilterType type;
    double freq, gainDb, q;
};
constexpr CompBand kColorComp[] = {
    { anniaudio::dsp::FilterType::LowShelf, 70.0, 7.0, 0.707 },
    { anniaudio::dsp::FilterType::Peak, 160.0, -3.0, 1.2 },
    { anniaudio::dsp::FilterType::Peak, 2500.0, -12.0, 0.8 },
    { anniaudio::dsp::FilterType::Peak, 4000.0, -13.0, 1.1 },
    { anniaudio::dsp::FilterType::HighShelf, 8000.0, -4.0, 0.707 },
};

bool parseApplicationPid(const std::string& s, uint32_t& pid)
{
    try {
        size_t pos = 0;
        unsigned long long v = std::stoull(s, &pos);
        if (pos != s.size() || v > UINT32_MAX) return false;
        pid = static_cast<uint32_t>(v);
        return true;
    } catch (const std::exception&) {
        return false;
    }
}

} // namespace

class InputProcessor::Impl {
public:
    Impl() = default;
    ~Impl() { stop(); }

    bool init(const InputProcessorConfig& cfg);
    bool start();
    void stop();
    bool running() const { return running_.load(); }

    MultiReaderRingBuffer& outputRing() { return ring_; }
    const SampleClock& sampleClock() const { return clock_; }
    float captureMs() const { return captureMs_.load(); }
    float periodMs() const
    {
        // Application loopback: the render engine's period, 10 ms.
        return periodFrames_ && captureRate_
                   ? 1000.0f * static_cast<float>(periodFrames_) / static_cast<float>(captureRate_)
                   : 10.0f;
    }

    void setLevel(float volume, bool muted) { gain_.store(muted ? 0.0f : std::clamp(volume, 0.0f, 2.0f)); }
    // Ramps from the last packet's gain to the requested one (capture thread).
    void applyGain(float* data, uint32_t frames)
    {
        const float target = gain_.load();
        if (target == appliedGain_ && target == 1.0f) return;
        const float step = frames ? (target - appliedGain_) / static_cast<float>(frames) : 0.0f;
        float g = appliedGain_;
        for (uint32_t f = 0; f < frames; ++f) {
            g += step;
            data[static_cast<size_t>(f) * kProcessingChannels] *= g;
            data[static_cast<size_t>(f) * kProcessingChannels + 1] *= g;
        }
        appliedGain_ = target;
    }

    void setDirection(float az, float el)
    {
        reqAz_.store(az);
        reqEl_.store(el);
        dirDirty_.store(true);
    }

    float peak() const { return peak_.load(); }
    float rms() const { return rms_.load(); }
    bool deviceLost() const { return deviceLost_.load(); }
    const std::string& lastError() const { return lastError_; }
    bool deviceMissing() const { return deviceMissing_; }
    uint32_t capturedPid() const { return capturedPid_; }

private:
    struct DspState {
        std::unique_ptr<anniaudio::dsp::NoiseSuppressor> denoiser;
        std::unique_ptr<anniaudio::dsp::EqChain> eq;
        std::unique_ptr<anniaudio::dsp::Spatializer> spatialL;
        std::unique_ptr<anniaudio::dsp::Spatializer> spatialR;
        std::unique_ptr<anniaudio::dsp::EqChain> colorEq;
    };

    bool openEndpointCapture(const std::string& sourceHint);
    bool openApplicationLoopback(uint32_t pid);
    bool setupDsp(const InputProcessorConfig& cfg);
    void setupDspBuffers(uint32_t captureBufFrames);
    void cleanup();
    void run();
    void processPacket();
    void applyDirectionIfNeeded();
    void updateLevels(const float* data, size_t n);
    bool fail(const char* fmt, ...);

    InputProcessorConfig cfg_;

    std::thread thread_;
    HANDLE stopEvent_ = nullptr;
    HANDLE captureEvent_ = nullptr;

    ComPtr<IMMDeviceEnumerator> enumerator_;
    ComPtr<IAudioClient> captureAC_;
    ComPtr<IAudioCaptureClient> captureSvc_;
    WfxPtr captureFmt_;

    uint32_t captureCh_ = 0;
    uint32_t captureRate_ = 0;
    bool captureIsFloat_ = false;
    bool captureIsLoopback_ = false;
    uint32_t captureBufFrames_ = 0;

    double srcToProcRatio_ = 1.0;
    double srcPhaseL_ = 0.0, srcPhaseR_ = 0.0;
    uint32_t cvtMax_ = 0;

    DspState dsp_;

    // Scratch buffers (pre-allocated before the audio thread runs).
    std::vector<float> captureTmp_;
    std::vector<float> chL_;
    std::vector<float> chR_;
    std::vector<float> resL_;
    std::vector<float> resR_;
    std::vector<float> spkTmp_;
    std::vector<float> mixTmp_;

    MultiReaderRingBuffer ring_;
    SampleClock clock_{ kProcessingRate * kProcessingChannels };
    std::atomic<float> captureMs_{ 0.0f };
    uint32_t periodFrames_ = 0; // the device period in use (endpoint captures)
    void stampPacket(UINT64 qpcFirstFrame, UINT32 frames, DWORD flags);

    std::atomic<bool> running_{ false };
    std::atomic<bool> started_{ false };
    std::atomic<bool> dirDirty_{ false };
    std::atomic<float> reqAz_{ 0.0f };
    std::atomic<float> reqEl_{ 0.0f };
    float appliedAz_ = 0.0f;
    float appliedEl_ = 0.0f;

    std::atomic<float> gain_{ 1.0f }; // requested (0 while muted)
    float appliedGain_ = 1.0f;        // capture thread only
    std::atomic<float> peak_{ 0.0f };
    std::atomic<float> rms_{ 0.0f };

    // Set when WASAPI reports the endpoint gone (unplugged/disabled); the
    // capture thread then exits and the input stays silent until re-created.
    std::atomic<bool> deviceLost_{ false };
    // Reason the last init()/start() failed; written only on the control thread.
    std::string lastError_;
    bool deviceMissing_ = false;
    uint32_t capturedPid_ = 0;
};

InputProcessor::InputProcessor() : p(std::make_unique<Impl>()) {}
InputProcessor::~InputProcessor() = default;

bool InputProcessor::init(const InputProcessorConfig& cfg)
{
    return p->init(cfg);
}
bool InputProcessor::start()
{
    return p->start();
}
void InputProcessor::stop()
{
    p->stop();
}
bool InputProcessor::running() const
{
    return p->running();
}
MultiReaderRingBuffer& InputProcessor::outputRing()
{
    return p->outputRing();
}
void InputProcessor::setLevel(float volume, bool muted)
{
    p->setLevel(volume, muted);
}
void InputProcessor::setDirection(float az, float el)
{
    p->setDirection(az, el);
}
float InputProcessor::peak() const
{
    return p->peak();
}
float InputProcessor::rms() const
{
    return p->rms();
}
float InputProcessor::captureMs() const
{
    return p->captureMs();
}
float InputProcessor::periodMs() const
{
    return p->periodMs();
}
const SampleClock& InputProcessor::sampleClock() const
{
    return p->sampleClock();
}
bool InputProcessor::deviceLost() const
{
    return p->deviceLost();
}
std::string InputProcessor::lastError() const
{
    return p->lastError();
}

bool InputProcessor::deviceMissing() const
{
    return p->deviceMissing();
}
uint32_t InputProcessor::capturedPid() const
{
    return p->capturedPid();
}

// Log an error for this input and remember it as lastError_. Always returns false
// so init paths can `return fail(...)`.
bool InputProcessor::Impl::fail(const char* fmt, ...)
{
    char buf[512];
    va_list args;
    va_start(args, fmt);
    std::vsnprintf(buf, sizeof(buf), fmt, args);
    va_end(args);
    lastError_ = buf;
    ANNI_LOGE("input", "'%s': %s", cfg_.name.c_str(), buf);
    return false;
}

bool InputProcessor::Impl::init(const InputProcessorConfig& cfg)
{
    stop();
    cfg_ = cfg;
    setLevel(cfg.volume, cfg.muted);
    appliedGain_ = gain_.load();
    lastError_.clear();
    deviceMissing_ = false;
    capturedPid_ = 0;
    periodFrames_ = 0;
    deviceLost_.store(false);

    EnsureComInitializedOnThisThread();

    HRESULT hr =
        CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&enumerator_));
    if (FAILED(hr) || !enumerator_) {
        return fail("CoCreateInstance(MMDeviceEnumerator) failed 0x%08X", (unsigned)hr);
    }

    bool ok = false;
    if (cfg_.type == "application") {
        uint32_t pid = 0;
        if (isExecutableName(cfg_.source)) {
            // Follow the app by name: capture its root process (and so its
            // whole process tree). Not running is a normal state, like an
            // unplugged device; the matrix re-attaches when it starts.
            pid = findAppRoot(listProcesses(), cfg_.source);
            if (!pid) {
                deviceMissing_ = true;
                lastError_ = "'" + cfg_.source + "' is not running";
                return false;
            }
        } else if (!parseApplicationPid(cfg_.source, pid)) {
            return fail("invalid application process id '%s'", cfg_.source.c_str());
        }
        capturedPid_ = pid;
        ok = openApplicationLoopback(pid);
    } else {
        ok = openEndpointCapture(cfg_.source);
    }
    if (!ok) return false;

    return setupDsp(cfg_);
}

bool InputProcessor::Impl::openEndpointCapture(const std::string& sourceHint)
{
    EDataFlow foundFlow = eAll;
    ComPtr<IMMDevice> dev = findAnyDevice(enumerator_.Get(), sourceHint, &foundFlow);
    if (!dev) {
        // Not connected is a normal state. No log line here: the matrix retries
        // every minute and reports the state changes itself.
        deviceMissing_ = true;
        lastError_ = "'" + sourceHint + "' is not connected";
        return false;
    }
    captureIsLoopback_ = (foundFlow == eRender);

    HRESULT hr = dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                               reinterpret_cast<void**>(captureAC_.GetAddressOf()));
    if (FAILED(hr) || !captureAC_)
        return fail("could not activate '%s' (0x%08X)", sourceHint.c_str(), (unsigned)hr);

    WAVEFORMATEX* raw = nullptr;
    hr = captureAC_->GetMixFormat(&raw);
    if (FAILED(hr) || !raw) return fail("GetMixFormat failed 0x%08X", (unsigned)hr);
    captureFmt_.reset(raw);

    WfxPtr forced = tryForceFloat(captureAC_.Get(), captureFmt_.get());
    if (forced) captureFmt_ = std::move(forced);

    captureCh_ = captureFmt_->nChannels;
    captureRate_ = captureFmt_->nSamplesPerSec;
    captureIsFloat_ = isFloatWfx(captureFmt_.get());

    DWORD flags = AUDCLNT_STREAMFLAGS_EVENTCALLBACK;
    if (captureIsLoopback_) flags |= AUDCLNT_STREAMFLAGS_LOOPBACK;

    // A recording device that offers short periods delivers small packets
    // sooner (about 3 ms instead of 10). Not with noise suppression: RNNoise
    // works on whole 10 ms blocks.
    periodFrames_ = 0;
    if (!captureIsLoopback_ && !cfg_.denoise) {
        periodFrames_ = initShortPeriod(captureAC_.Get(), captureFmt_.get(), flags);
        if (!periodFrames_) {
            // A failed initialization leaves the client unusable.
            captureAC_.Reset();
            hr = dev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                               reinterpret_cast<void**>(captureAC_.GetAddressOf()));
            if (FAILED(hr) || !captureAC_)
                return fail("could not activate '%s' (0x%08X)", sourceHint.c_str(), (unsigned)hr);
        }
    }
    if (!periodFrames_) {
        hr = captureAC_->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, kDefaultBuffer100Ns, 0,
                                    captureFmt_.get(), nullptr);
        if (FAILED(hr)) {
            captureAC_.Reset();
            return fail("capture Initialize failed 0x%08X (device busy or in exclusive mode?)", (unsigned)hr);
        }
        REFERENCE_TIME defaultPeriod = 0, minPeriod = 0;
        periodFrames_ =
            SUCCEEDED(captureAC_->GetDevicePeriod(&defaultPeriod, &minPeriod)) && defaultPeriod > 0
                ? static_cast<uint32_t>(defaultPeriod * captureRate_ / 10000000)
                : captureRate_ / 100;
    }

    captureEvent_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    if (!captureEvent_) {
        captureAC_.Reset();
        return false;
    }
    hr = captureAC_->SetEventHandle(captureEvent_);
    if (FAILED(hr)) {
        CloseHandle(captureEvent_);
        captureEvent_ = nullptr;
        captureAC_.Reset();
        return fail("capture SetEventHandle failed 0x%08X", (unsigned)hr);
    }

    hr = captureAC_->GetService(IID_PPV_ARGS(&captureSvc_));
    if (FAILED(hr) || !captureSvc_) {
        CloseHandle(captureEvent_);
        captureEvent_ = nullptr;
        captureAC_.Reset();
        return false;
    }

    UINT32 bufFrames = 0;
    hr = captureAC_->GetBufferSize(&bufFrames);
    captureBufFrames_ = checkedBufferFrames(hr, bufFrames, captureRate_);

    ANNI_LOGI("input", "'%s' capturing %s%s: %u Hz, %u ch, %s", cfg_.name.c_str(), sourceHint.c_str(),
              captureIsLoopback_ ? " (loopback)" : "", captureRate_, captureCh_,
              captureIsFloat_ ? "float" : "pcm");
    return true;
}

bool InputProcessor::Impl::openApplicationLoopback(uint32_t pid)
{
    captureAC_ = activateProcessLoopbackClient(pid);
    if (!captureAC_) return fail("process loopback activation failed for pid %u (process gone?)", pid);

    WAVEFORMATEXTENSIBLE wfex;
    initProcessLoopbackFormat(wfex);

    DWORD flags =
        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM;
    HRESULT hr = captureAC_->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 0, 0,
                                        reinterpret_cast<const WAVEFORMATEX*>(&wfex), nullptr);
    if (FAILED(hr)) {
        captureAC_.Reset();
        return fail("process loopback Initialize failed for pid %u: 0x%08X", pid, (unsigned)hr);
    }

    captureEvent_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    if (!captureEvent_) {
        captureAC_.Reset();
        return false;
    }
    hr = captureAC_->SetEventHandle(captureEvent_);
    if (FAILED(hr)) {
        CloseHandle(captureEvent_);
        captureEvent_ = nullptr;
        captureAC_.Reset();
        return fail("SetEventHandle failed for pid %u: 0x%08X", pid, (unsigned)hr);
    }

    hr = captureAC_->GetService(IID_PPV_ARGS(&captureSvc_));
    if (FAILED(hr) || !captureSvc_) {
        CloseHandle(captureEvent_);
        captureEvent_ = nullptr;
        captureAC_.Reset();
        return false;
    }

    // Not GetBufferSize: on Windows Server 2022 it reports success here and
    // returns memory nobody has written (found with AddressSanitizer), so the
    // engine asked for gigabytes. Room for two of Windows' 10 ms packets.
    captureBufFrames_ = wfex.Format.nSamplesPerSec / 50;

    captureCh_ = wfex.Format.nChannels;
    captureRate_ = wfex.Format.nSamplesPerSec;
    captureIsFloat_ = true;
    captureIsLoopback_ = true;

    ANNI_LOGI("input", "'%s' capturing pid %u: %u Hz, %u ch, float", cfg_.name.c_str(), pid, captureRate_,
              captureCh_);
    return true;
}

bool InputProcessor::Impl::setupDsp(const InputProcessorConfig& cfg)
{
    srcToProcRatio_ = static_cast<double>(kProcessingRate) / static_cast<double>(captureRate_);
    cvtMax_ = static_cast<uint32_t>(std::ceil(static_cast<double>(captureBufFrames_) * srcToProcRatio_)) +
              kProcessingChannels;

    setupDspBuffers(captureBufFrames_);

    if (cfg.denoise) {
        if (captureRate_ == 48000) {
            dsp_.denoiser = std::make_unique<anniaudio::dsp::NoiseSuppressor>();
            dsp_.denoiser->prepare(captureCh_);
            if (!dsp_.denoiser->prepared()) {
                ANNI_LOGW("input", "'%s': denoise init failed, continuing without it", cfg_.name.c_str());
                dsp_.denoiser.reset();
            } else {
                ANNI_LOGI("input", "'%s': denoise enabled (%u ch)", cfg_.name.c_str(), captureCh_);
            }
        } else {
            ANNI_LOGW("input", "'%s': denoise skipped, capture rate %u Hz != 48000 Hz", cfg_.name.c_str(),
                      captureRate_);
        }
    }

    if (cfg.eqPreset == "voice") {
        dsp_.eq = std::make_unique<anniaudio::dsp::EqChain>();
        dsp_.eq->addBand(anniaudio::dsp::FilterType::HighPass, 80.0, 0.0, 0.707);
        dsp_.eq->addBand(anniaudio::dsp::FilterType::Peak, 250.0, -2.0, 1.0);
        dsp_.eq->addBand(anniaudio::dsp::FilterType::Peak, 3000.0, 2.5, 1.0);
        dsp_.eq->addBand(anniaudio::dsp::FilterType::HighShelf, 8000.0, 1.5, 0.707);
        dsp_.eq->prepare(static_cast<double>(captureRate_), captureCh_);
        ANNI_LOGI("input", "'%s': voice EQ enabled", cfg_.name.c_str());
    } else if (!cfg.eqPreset.empty()) {
        ANNI_LOGW("input", "'%s': unknown eq preset '%s' (available: voice)", cfg_.name.c_str(),
                  cfg.eqPreset.c_str());
    }

    if (cfg.spatial) {
        const std::string sofa = resolveHrtfPath(cfg.hrtfPath);
        dsp_.spatialL = std::make_unique<anniaudio::dsp::Spatializer>();
        dsp_.spatialR = std::make_unique<anniaudio::dsp::Spatializer>();
        bool okL = dsp_.spatialL->loadHrtf(sofa, static_cast<double>(kProcessingRate), cvtMax_);
        bool okR = dsp_.spatialR->loadHrtf(sofa, static_cast<double>(kProcessingRate), cvtMax_);
        if (okL && okR) {
            dsp_.spatialL->setDirection(cfg.azimuth + kSpatialSpreadDeg, cfg.elevation);
            dsp_.spatialR->setDirection(cfg.azimuth - kSpatialSpreadDeg, cfg.elevation);
            appliedAz_ = cfg.azimuth;
            appliedEl_ = cfg.elevation;
            reqAz_.store(cfg.azimuth);
            reqEl_.store(cfg.elevation);

            dsp_.colorEq = std::make_unique<anniaudio::dsp::EqChain>();
            for (const auto& b : kColorComp) dsp_.colorEq->addBand(b.type, b.freq, b.gainDb, b.q);
            dsp_.colorEq->prepare(static_cast<double>(kProcessingRate), kProcessingChannels);

            ANNI_LOGI("input", "'%s': spatial enabled (az=%.0f el=%.0f, %u taps @ %u Hz)", cfg_.name.c_str(),
                      cfg.azimuth, cfg.elevation, dsp_.spatialL->irLength(), kProcessingRate);
        } else {
            ANNI_LOGW("input", "'%s': spatial disabled, HRTF '%s' failed to load", cfg_.name.c_str(),
                      sofa.c_str());
            dsp_.spatialL.reset();
            dsp_.spatialR.reset();
        }
    }

    // Output ring: a few seconds of headroom at 48 kHz stereo.
    ring_.init(static_cast<size_t>(kProcessingRate) * kProcessingChannels * 4);
    return true;
}

void InputProcessor::Impl::setupDspBuffers(uint32_t captureBufFrames)
{
    captureTmp_.resize(static_cast<size_t>(captureBufFrames) * captureCh_);
    chL_.resize(static_cast<size_t>(captureBufFrames) + 1);
    chR_.resize(static_cast<size_t>(captureBufFrames) + 1);
    resL_.resize(static_cast<size_t>(cvtMax_) + 1);
    resR_.resize(static_cast<size_t>(cvtMax_) + 1);
    spkTmp_.resize(static_cast<size_t>(cvtMax_) * 2 + 2);
    mixTmp_.resize(static_cast<size_t>(cvtMax_) * 2 + 2);
}

bool InputProcessor::Impl::start()
{
    if (running_.load() || !captureAC_) return false;

    stopEvent_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    if (!stopEvent_) return false;

    HRESULT hr = captureAC_->Start();
    if (FAILED(hr)) {
        CloseHandle(stopEvent_);
        stopEvent_ = nullptr;
        return fail("capture Start failed 0x%08X", (unsigned)hr);
    }

    started_.store(true);
    running_.store(true);
    thread_ = std::thread([this]() {
        log::nameThisThread(L"input");
        run();
    });
    return true;
}

void InputProcessor::Impl::stop()
{
    if (!running_.exchange(false)) return;

    if (stopEvent_) SetEvent(stopEvent_);
    if (thread_.joinable()) thread_.join();

    if (started_ && captureAC_) {
        captureAC_->Stop();
        started_.store(false);
    }

    cleanup();
}

void InputProcessor::Impl::cleanup()
{
    if (captureEvent_) {
        CloseHandle(captureEvent_);
        captureEvent_ = nullptr;
    }
    if (stopEvent_) {
        CloseHandle(stopEvent_);
        stopEvent_ = nullptr;
    }
    captureSvc_.Reset();
    captureAC_.Reset();
    captureFmt_.reset();
    enumerator_.Reset();

    dsp_.denoiser.reset();
    dsp_.eq.reset();
    dsp_.spatialL.reset();
    dsp_.spatialR.reset();
    dsp_.colorEq.reset();

    thread_ = std::thread();
}

void InputProcessor::Impl::run()
{
    DWORD taskIndex = 0;
    HANDLE avTask = AvSetMmThreadCharacteristicsW(L"Pro Audio", &taskIndex);

    HANDLE handles[2] = { stopEvent_, captureEvent_ };

    // A removed/disabled endpoint stops signalling the capture event, so wait
    // with a timeout and probe the client; any failing call means the device is
    // gone (AUDCLNT_E_DEVICE_INVALIDATED and friends).
    while (running_.load()) {
        DWORD wait = WaitForMultipleObjects(2, handles, FALSE, 1000);
        if (wait == WAIT_OBJECT_0) break;

        applyDirectionIfNeeded();

        UINT32 frames = 0;
        HRESULT hr = captureSvc_->GetNextPacketSize(&frames);
        while (running_.load() && SUCCEEDED(hr) && frames > 0) {
            processPacket();
            applyDirectionIfNeeded();
            hr = captureSvc_->GetNextPacketSize(&frames);
        }
        if (FAILED(hr)) {
            deviceLost_.store(true);
            peak_.store(0.0f);
            rms_.store(0.0f);
            if (deviceWentAway(hr))
                ANNI_LOGI("input", "'%s': the device went away (0x%08X)", cfg_.name.c_str(), (unsigned)hr);
            else
                ANNI_LOGE("input", "'%s': capture device lost (0x%08X)", cfg_.name.c_str(), (unsigned)hr);
            break;
        }
    }

    if (avTask) AvRevertMmThreadCharacteristics(avTask);
}

void InputProcessor::Impl::applyDirectionIfNeeded()
{
    if (!dsp_.spatialL || !dirDirty_.exchange(false)) return;
    float az = reqAz_.load();
    float el = reqEl_.load();
    if (az != appliedAz_ || el != appliedEl_) {
        dsp_.spatialL->setDirection(az + kSpatialSpreadDeg, el);
        dsp_.spatialR->setDirection(az - kSpatialSpreadDeg, el);
        appliedAz_ = az;
        appliedEl_ = el;
    }
}

void InputProcessor::Impl::processPacket()
{
    BYTE* data = nullptr;
    UINT32 frames = 0;
    DWORD flags = 0;
    UINT64 devicePosition = 0, qpcPosition = 0;
    HRESULT hr = captureSvc_->GetBuffer(&data, &frames, &flags, &devicePosition, &qpcPosition);
    if (FAILED(hr) || frames == 0) return;

    const size_t sampleCount = static_cast<size_t>(frames) * captureCh_;
    if (captureTmp_.size() < sampleCount) captureTmp_.resize(sampleCount);

    if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
        std::fill_n(captureTmp_.data(), sampleCount, 0.0f);
    } else if (captureIsFloat_) {
        std::copy(reinterpret_cast<const float*>(data), reinterpret_cast<const float*>(data) + sampleCount,
                  captureTmp_.data());
    } else {
        pcm16ToFloat(data, sampleCount, captureTmp_.data());
    }

    if (dsp_.denoiser) dsp_.denoiser->process(captureTmp_.data(), frames, captureCh_);
    if (dsp_.eq) dsp_.eq->process(captureTmp_.data(), frames, captureCh_);

    // Extract front left/right (mono -> duplicate) at capture rate.
    if (chL_.size() < frames) {
        chL_.resize(frames);
        chR_.resize(frames);
    }
    const uint32_t cc = captureCh_;
    for (uint32_t f = 0; f < frames; ++f) {
        const float* fr = &captureTmp_[static_cast<size_t>(f) * cc];
        chL_[f] = fr[0];
        chR_[f] = (cc >= 2) ? fr[1] : fr[0];
    }

    if (dsp_.spatialL) {
        uint32_t oL = convertBuffer(chL_.data(), frames, 1, resL_.data(), static_cast<uint32_t>(resL_.size()),
                                    1, srcToProcRatio_, srcPhaseL_);
        uint32_t oR = convertBuffer(chR_.data(), frames, 1, resR_.data(), static_cast<uint32_t>(resR_.size()),
                                    1, srcToProcRatio_, srcPhaseR_);
        const uint32_t outFrames = std::min(oL, oR);

        if (spkTmp_.size() < static_cast<size_t>(outFrames) * 2)
            spkTmp_.resize(static_cast<size_t>(outFrames) * 2 + 2);
        if (mixTmp_.size() < static_cast<size_t>(outFrames) * 2)
            mixTmp_.resize(static_cast<size_t>(outFrames) * 2 + 2);

        std::fill_n(mixTmp_.data(), static_cast<size_t>(outFrames) * 2, 0.0f);
        dsp_.spatialL->process(resL_.data(), spkTmp_.data(), outFrames);
        for (uint32_t i = 0; i < static_cast<size_t>(outFrames) * 2; ++i) mixTmp_[i] += spkTmp_[i];
        dsp_.spatialR->process(resR_.data(), spkTmp_.data(), outFrames);
        for (uint32_t i = 0; i < static_cast<size_t>(outFrames) * 2; ++i) mixTmp_[i] += spkTmp_[i];

        if (dsp_.colorEq) dsp_.colorEq->process(mixTmp_.data(), outFrames, kProcessingChannels);

        applyGain(mixTmp_.data(), outFrames);
        updateLevels(mixTmp_.data(), static_cast<size_t>(outFrames) * kProcessingChannels);
        ring_.write(mixTmp_.data(), static_cast<size_t>(outFrames) * kProcessingChannels);
    } else {
        // Non-spatial: resample the stereo L/R pair directly into mixTmp.
        uint32_t outFrames = convertBuffer(captureTmp_.data(), frames, captureCh_, mixTmp_.data(),
                                           static_cast<uint32_t>(mixTmp_.size() / kProcessingChannels),
                                           kProcessingChannels, srcToProcRatio_, srcPhaseL_);

        // convertBuffer zeros extra channels, but for mono it only copies L and zeroes R.
        // Duplicate mono to both channels for a proper stereo feed.
        if (captureCh_ == 1) {
            for (uint32_t f = 0; f < outFrames; ++f) {
                float v = mixTmp_[static_cast<size_t>(f) * kProcessingChannels];
                mixTmp_[static_cast<size_t>(f) * kProcessingChannels + 1] = v;
            }
        }

        applyGain(mixTmp_.data(), outFrames);
        updateLevels(mixTmp_.data(), static_cast<size_t>(outFrames) * kProcessingChannels);
        ring_.write(mixTmp_.data(), static_cast<size_t>(outFrames) * kProcessingChannels);
    }

    stampPacket(qpcPosition, frames, flags);
    captureSvc_->ReleaseBuffer(frames);
}

void InputProcessor::Impl::stampPacket(UINT64 qpcFirstFrame, UINT32 frames, DWORD flags)
{
    // qpcFirstFrame: when the device recorded the packet's first frame (QPC,
    // 100 ns). The ring now ends with the packet's last frame, recorded one
    // packet later.
    if (qpcFirstFrame == 0 || (flags & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR)) return;
    const int64_t end = static_cast<int64_t>(qpcFirstFrame) +
                        static_cast<int64_t>(frames) * 10000000LL / static_cast<int64_t>(captureRate_);
    clock_.publish(ring_.head(), end);
    const float age = static_cast<float>(qpcNow100ns() - end) / 10000.0f;
    if (age < 0.0f || age > 5000.0f) return; // a clock glitch, not a delay
    const float prev = captureMs_.load();
    captureMs_.store(prev == 0.0f ? age : prev + 0.05f * (age - prev));
}

void InputProcessor::Impl::updateLevels(const float* data, size_t n)
{
    float maxAbs = 0.0f;
    float sumSq = 0.0f;
    for (size_t i = 0; i < n; ++i) {
        float a = std::fabs(data[i]);
        if (a > maxAbs) maxAbs = a;
        sumSq += data[i] * data[i];
    }
    peak_.store(maxAbs);
    rms_.store(n > 0 ? std::sqrt(sumSq / static_cast<float>(n)) : 0.0f);
}

} // namespace anniaudio::core
