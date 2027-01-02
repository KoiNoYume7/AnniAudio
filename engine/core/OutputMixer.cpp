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

#include "OutputMixer.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <thread>

#include <windows.h>
#include <avrt.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <endpointvolume.h>
#include <functiondiscoverykeys_devpkey.h>

#include "log.hpp"

#pragma comment(lib, "mmdevapi.lib")
#pragma comment(lib, "avrt.lib")

namespace anniaudio::core {

namespace {

constexpr UINT64 kDefaultBuffer100Ns = 2000000; // 200 ms shared buffer
constexpr float kLimiterCeiling = 0.988553f;    // the limiter's ceiling: -0.1 dB
std::atomic<uint32_t> testMixDelayMs{ 0 };      // slowMixForTests()

// Tags the volume changes the engine makes itself, so the notifications for
// them can be told apart from Windows' own (they carry the same value anyway).
// {6B1E1D52-6A3C-4F0B-9D59-3C2E8E0A5A71}
constexpr GUID kVolumeContext = {
    0x6b1e1d52, 0x6a3c, 0x4f0b, { 0x9d, 0x59, 0x3c, 0x2e, 0x8e, 0x0a, 0x5a, 0x71 }
};

// Receives Windows' volume/mute notifications for one endpoint and keeps the
// latest values. A COM object of its own, so a notification still in flight
// while the output closes never touches a destroyed OutputMixer.
class EndpointVolumeWatcher : public IAudioEndpointVolumeCallback {
public:
    std::atomic<float> volume{ 1.0f };
    std::atomic<bool> muted{ false };

    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs_; }
    ULONG STDMETHODCALLTYPE Release() override
    {
        const ULONG n = --refs_;
        if (n == 0) delete this;
        return n;
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** out) override
    {
        if (!out) return E_POINTER;
        if (riid == __uuidof(IUnknown) || riid == __uuidof(IAudioEndpointVolumeCallback)) {
            *out = static_cast<IAudioEndpointVolumeCallback*>(this);
            AddRef();
            return S_OK;
        }
        *out = nullptr;
        return E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE OnNotify(PAUDIO_VOLUME_NOTIFICATION_DATA data) override
    {
        if (!data) return E_INVALIDARG;
        volume.store(data->fMasterVolume);
        muted.store(data->bMuted != FALSE);
        return S_OK;
    }

private:
    std::atomic<ULONG> refs_{ 1 };
};

} // namespace

class OutputMixer::Impl {
public:
    Impl() = default;
    ~Impl()
    {
        stop();
        release();
    }

    bool init(const std::string& outputHint);
    bool start();
    void stop();
    bool running() const { return running_.load() && !deviceLost_.load(); }
    bool isOpen() const { return renderAC_ && renderSvc_; }
    bool deviceLost() const { return deviceLost_.load(); }
    const std::string& lastError() const { return lastError_; }
    bool deviceMissing() const { return deviceMissing_; }

    void addGroupBus(std::shared_ptr<GroupBus> bus)
    {
        std::lock_guard<std::mutex> lk(busesMutex_);
        applyLagBounds(*bus);
        if (std::find(buses_.begin(), buses_.end(), bus) == buses_.end()) buses_.push_back(bus);
    }
    uint32_t effectiveLatencyMs() const
    {
        const uint32_t ms = latencyMs_.load();
        if (ms || renderRate_ == 0) return ms ? ms : OutputMixer::kAutoMaxLatencyMs;
        return 1000 * autoTargetFrames() / renderRate_;
    }
    // The automatic queue, in frames.
    uint32_t autoTargetFrames() const
    {
        return shortPeriod_ ? renderBufFrames_ : autoPeriods_.load() * periodFrames_;
    }
    void applyLagBounds(GroupBus& bus) const
    {
        if (effectiveLatencyMs() < OutputMixer::kLowLatencyBelowMs) {
            bus.setLagBounds(GroupBus::kLowLatencyMaxLagMs, GroupBus::kLowLatencyKeepLagMs);
        } else {
            bus.setLagBounds(GroupBus::kMaxLagMs, GroupBus::kKeepLagMs);
        }
    }
    void setLatencyMs(uint32_t ms)
    {
        latencyMs_.store(ms);
        std::lock_guard<std::mutex> lk(busesMutex_);
        for (auto& b : buses_) applyLagBounds(*b);
    }
    uint32_t latencyMs() const { return latencyMs_.load(); }
    float bufferedMs() const { return bufferedMs_.load(); }
    float sourceMs() const { return sourceMs_.load(); }
    float pathMs() const { return pathMs_.load(); }
    float periodMs() const
    {
        return renderRate_ ? 1000.0f * static_cast<float>(periodFrames_) / static_cast<float>(renderRate_)
                           : 0.0f;
    }
    bool shortPeriod() const { return shortPeriod_; }
    bool shortFailed() const { return shortFailed_.load(); }
    float shortFailedPpm() const { return shortFailedPpm_.load(); }
    void setShortAllowed(bool allowed) { shortAllowed_ = allowed; }
    uint64_t glitches() const { return glitches_.load(); }
    uint64_t underruns() const
    {
        std::lock_guard<std::mutex> lk(busesMutex_);
        uint64_t n = 0;
        for (const auto& b : buses_)
            if (b) n += b->underrunCount();
        return n;
    }
    float driftPpm() const { return driftPpm_.load(); }
    float heldPeak() const { return heldPeak_.get(); }
    void removeGroupBus(const GroupBus* bus)
    {
        std::lock_guard<std::mutex> lk(busesMutex_);
        buses_.erase(std::remove_if(buses_.begin(), buses_.end(),
                                    [bus](const std::shared_ptr<GroupBus>& b) { return b.get() == bus; }),
                     buses_.end());
    }
    bool hasGroupBus(const GroupBus* bus) const
    {
        std::lock_guard<std::mutex> lk(busesMutex_);
        return std::any_of(buses_.begin(), buses_.end(),
                           [bus](const std::shared_ptr<GroupBus>& b) { return b.get() == bus; });
    }
    size_t groupBusCount() const
    {
        std::lock_guard<std::mutex> lk(busesMutex_);
        return buses_.size();
    }
    void injectDeviceLoss() { injectLoss_.store(true); }
    void failNextInit(const std::string& reason) { failInit_ = reason; }

    void setMasterVolume(float v);
    void setMasterMuted(bool muted);
    float masterVolume() const
    {
        return windowsVolumeLinked() ? watcher_->volume.load() : masterVolume_.load();
    }
    bool masterMuted() const { return windowsVolumeLinked() ? watcher_->muted.load() : masterMuted_.load(); }
    void setSoftwareLevels(float v, bool muted)
    {
        masterVolume_.store(v);
        masterMuted_.store(muted);
    }
    void setWindowsVolumeLinked(bool linked);
    bool windowsVolumeLinked() const { return linkRequested_.load() && endpointVolume_ && watcher_; }
    float masterPeak() const { return masterPeak_.load(); }
    float masterRms() const { return masterRms_.load(); }

    const std::string& outputName() const { return outputName_; }

private:
    void run();
    void processRender();
    void release();
    void openEndpointVolume();
    bool fail(const char* fmt, ...);

    std::string outputName_;

    std::thread thread_;
    HANDLE stopEvent_ = nullptr;
    HANDLE renderEvent_ = nullptr;

    ComPtr<IMMDeviceEnumerator> enumerator_;
    ComPtr<IMMDevice> renderDev_;
    ComPtr<IAudioClient> renderAC_;
    ComPtr<IAudioRenderClient> renderSvc_;
    ComPtr<IAudioClock> clock_;
    UINT64 clockFreq_ = 0;
    uint64_t framesWritten_ = 0; // since the stream's position last reset
    std::atomic<float> pathMs_{ 0.0f };
    int64_t playTimeOfNextFrame();

public:
    // Sound test signal: the control thread fills testSignal_ and sets the
    // state to kTestPending; the render thread plays it and ends in kTestDone.
    enum { kTestIdle, kTestPending, kTestPlaying, kTestDone };
    std::vector<float> testSignal_;
    size_t testPos_ = 0;
    std::atomic<int> testState_{ kTestIdle };
    std::atomic<int64_t> testWrittenAt_{ 0 };
    std::atomic<int64_t> testPlayAt_{ 0 };
    bool playTestSignal(std::vector<float> signal)
    {
        int s = testState_.load();
        if (s == kTestPending || s == kTestPlaying) return false;
        testSignal_ = std::move(signal);
        testPos_ = 0;
        testWrittenAt_.store(0);
        testPlayAt_.store(0);
        testState_.store(kTestPending, std::memory_order_release);
        return true;
    }

private:
    WfxPtr renderFmt_;

    // The device's Windows volume control; null if it has none.
    ComPtr<IAudioEndpointVolume> endpointVolume_;
    ComPtr<EndpointVolumeWatcher> watcher_;
    std::atomic<bool> linkRequested_{ false };

    uint32_t renderCh_ = 0;
    uint32_t renderRate_ = 0;
    uint32_t renderBufFrames_ = 0;
    uint32_t periodFrames_ = 0; // the device period in use
    bool shortPeriod_ = false;  // opened with a short period (IAudioClient3)
    bool shortAllowed_ = true;
    std::atomic<uint32_t> autoPeriods_{ OutputMixer::kAutoStartPeriods };
    // Short periods: checking the device keeps time (render thread), and
    // whether it failed (read by the matrix).
    int64_t rateStart_ = 0;
    int64_t rateQpc0_ = 0;
    double ratePos0_ = 0.0;
    uint32_t shortGlitches_ = 0;
    std::atomic<bool> shortFailed_{ false };
    std::atomic<float> shortFailedPpm_{ 0.0f }; // 0 = it kept glitching
    void noteGlitch();
    void checkRate(double positionFrames, int64_t qpc);
    bool wrote_ = false; // something written since start()
    std::atomic<uint64_t> glitches_{ 0 };
    std::atomic<uint32_t> latencyMs_{ 0 };
    std::atomic<float> bufferedMs_{ 0.0f };
    std::atomic<float> sourceMs_{ 0.0f };
    std::atomic<float> driftPpm_{ 0.0f };
    PeakHold heldPeak_;

    std::vector<float> mixBuf_;
    std::vector<float> groupBuf_;

    mutable std::mutex busesMutex_;
    std::vector<std::shared_ptr<GroupBus>> buses_;

    std::atomic<bool> running_{ false };
    std::atomic<bool> started_{ false };
    std::atomic<float> masterVolume_{ 1.0f };
    std::atomic<bool> masterMuted_{ false };
    std::atomic<float> masterPeak_{ 0.0f };
    std::atomic<float> masterRms_{ 0.0f };
    std::atomic<bool> deviceLost_{ false };
    std::atomic<bool> injectLoss_{ false }; // injectDeviceLoss(): playing, or at the next start
    std::string lastError_;
    bool deviceMissing_ = false;
    std::string failInit_; // failNextInit(); used by the thread that calls init()
};

OutputMixer::OutputMixer() : p(std::make_unique<Impl>()) {}
OutputMixer::~OutputMixer() = default;

bool OutputMixer::init(const std::string& outputHint)
{
    return p->init(outputHint);
}
bool OutputMixer::start()
{
    return p->start();
}
void OutputMixer::stop()
{
    p->stop();
}
bool OutputMixer::running() const
{
    return p->running();
}
void OutputMixer::addGroupBus(std::shared_ptr<GroupBus> bus)
{
    p->addGroupBus(bus);
}
void OutputMixer::removeGroupBus(const GroupBus* bus)
{
    p->removeGroupBus(bus);
}
bool OutputMixer::hasGroupBus(const GroupBus* bus) const
{
    return p->hasGroupBus(bus);
}
size_t OutputMixer::groupBusCount() const
{
    return p->groupBusCount();
}
void OutputMixer::injectDeviceLoss()
{
    p->injectDeviceLoss();
}
void OutputMixer::failNextInit(const std::string& reason)
{
    p->failNextInit(reason);
}
void OutputMixer::slowMixForTests(uint32_t ms)
{
    testMixDelayMs.store(ms);
}
void OutputMixer::setMasterVolume(float v)
{
    p->setMasterVolume(v);
}
void OutputMixer::setMasterMuted(bool muted)
{
    p->setMasterMuted(muted);
}
void OutputMixer::setLatencyMs(uint32_t ms)
{
    p->setLatencyMs(ms);
}
uint32_t OutputMixer::latencyMs() const
{
    return p->latencyMs();
}
float OutputMixer::bufferedMs() const
{
    return p->bufferedMs();
}

bool OutputMixer::playTestSignal(std::vector<float> signal)
{
    return p->playTestSignal(std::move(signal));
}

OutputMixer::TestSignalTiming OutputMixer::testSignalTiming() const
{
    TestSignalTiming t;
    t.done = p->testState_.load() == Impl::kTestDone;
    t.writtenAt = p->testWrittenAt_.load();
    t.playAt = p->testPlayAt_.load();
    return t;
}

float OutputMixer::periodMs() const
{
    return p->periodMs();
}
bool OutputMixer::shortPeriod() const
{
    return p->shortPeriod();
}
uint64_t OutputMixer::glitches() const
{
    return p->glitches();
}
uint64_t OutputMixer::underruns() const
{
    return p->underruns();
}

bool OutputMixer::shortPeriodFailed() const
{
    return p->shortFailed();
}
std::string OutputMixer::shortPeriodProblem() const
{
    if (!p->shortFailed()) return {};
    const float ppm = p->shortFailedPpm();
    if (ppm == 0.0f) return "it kept glitching";
    char buf[96];
    std::snprintf(buf, sizeof(buf), "its clock ran %+.0f ppm off", static_cast<double>(ppm));
    return buf;
}
void OutputMixer::setShortPeriodAllowed(bool allowed)
{
    p->setShortAllowed(allowed);
}

float OutputMixer::pathMs() const
{
    return p->pathMs();
}

float OutputMixer::sourceMs() const
{
    return p->sourceMs();
}

float OutputMixer::driftPpm() const
{
    return p->driftPpm();
}
float OutputMixer::heldPeak() const
{
    return p->heldPeak();
}
void OutputMixer::setSoftwareLevels(float v, bool muted)
{
    p->setSoftwareLevels(v, muted);
}
void OutputMixer::setWindowsVolumeLinked(bool linked)
{
    p->setWindowsVolumeLinked(linked);
}
bool OutputMixer::windowsVolumeLinked() const
{
    return p->windowsVolumeLinked();
}
float OutputMixer::masterVolume() const
{
    return p->masterVolume();
}
bool OutputMixer::masterMuted() const
{
    return p->masterMuted();
}
float OutputMixer::masterPeak() const
{
    return p->masterPeak();
}
float OutputMixer::masterRms() const
{
    return p->masterRms();
}
const std::string& OutputMixer::outputName() const
{
    return p->outputName();
}
bool OutputMixer::isOpen() const
{
    return p->isOpen();
}
bool OutputMixer::deviceLost() const
{
    return p->deviceLost();
}
std::string OutputMixer::lastError() const
{
    return p->lastError();
}

bool OutputMixer::deviceMissing() const
{
    return p->deviceMissing();
}

bool OutputMixer::Impl::fail(const char* fmt, ...)
{
    char buf[512];
    va_list args;
    va_start(args, fmt);
    std::vsnprintf(buf, sizeof(buf), fmt, args);
    va_end(args);
    lastError_ = buf;
    ANNI_LOGE("output", "%s", buf);
    return false;
}

bool OutputMixer::Impl::init(const std::string& outputHint)
{
    stop();
    release();
    lastError_.clear();
    deviceMissing_ = false;
    deviceLost_.store(false);
    if (!failInit_.empty()) {
        lastError_ = std::exchange(failInit_, std::string{});
        return false;
    }

    EnsureComInitializedOnThisThread();

    HRESULT hr = createDeviceEnumerator(enumerator_);
    if (FAILED(hr) || !enumerator_) {
        return fail("CoCreateInstance(MMDeviceEnumerator) failed 0x%08X", (unsigned)hr);
    }

    renderDev_ = findDevice(enumerator_.Get(), eRender, outputHint);
    if (!renderDev_) {
        // Not connected is a normal state. No log line here: the matrix retries
        // every minute and reports the state changes itself.
        deviceMissing_ = true;
        lastError_ = "'" + outputHint + "' is not connected";
        return false;
    }

    hr = renderDev_->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                              reinterpret_cast<void**>(renderAC_.GetAddressOf()));
    if (FAILED(hr) || !renderAC_)
        return fail("could not activate '%s' (0x%08X)", outputHint.c_str(), (unsigned)hr);

    // Render at a fixed 48 kHz stereo float format. With the automatic
    // latency, a device that offers short periods and already mixes in that
    // format gets them (its buffer is then only about two periods: the lowest
    // latency it can do). Otherwise the WASAPI engine resamples/channel-
    // converts to the endpoint, with the default period and a buffer that
    // holds any explicit latency setting.
    WAVEFORMATEXTENSIBLE wfex;
    initProcessLoopbackFormat(wfex);
    renderCh_ = wfex.Format.nChannels;
    renderRate_ = wfex.Format.nSamplesPerSec;

    shortPeriod_ = false;
    autoPeriods_.store(OutputMixer::kAutoStartPeriods);
    rateStart_ = rateQpc0_ = 0;
    shortGlitches_ = 0;
    shortFailed_.store(false);
    if (latencyMs_.load() == 0 && shortAllowed_) {
        WAVEFORMATEX* mix = nullptr;
        if (SUCCEEDED(renderAC_->GetMixFormat(&mix)) && mix) {
            WfxPtr mixFmt(mix);
            if (mix->nSamplesPerSec == renderRate_ && mix->nChannels == renderCh_ && isFloatWfx(mix)) {
                const uint32_t period =
                    initShortPeriod(renderAC_.Get(), mix, AUDCLNT_STREAMFLAGS_EVENTCALLBACK);
                if (period) {
                    renderFmt_ = std::move(mixFmt);
                    periodFrames_ = period;
                    shortPeriod_ = true;
                } else {
                    // A failed initialization leaves the client unusable.
                    renderAC_.Reset();
                    hr = renderDev_->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr,
                                              reinterpret_cast<void**>(renderAC_.GetAddressOf()));
                    if (FAILED(hr) || !renderAC_)
                        return fail("could not activate '%s' (0x%08X)", outputHint.c_str(), (unsigned)hr);
                }
            }
        }
    }

    if (!shortPeriod_) {
        WAVEFORMATEX* raw = reinterpret_cast<WAVEFORMATEX*>(CoTaskMemAlloc(sizeof(WAVEFORMATEXTENSIBLE)));
        if (!raw) return fail("out of memory");
        std::memcpy(raw, &wfex, sizeof(WAVEFORMATEXTENSIBLE));
        renderFmt_.reset(raw);

        DWORD flags = AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM;
        hr = renderAC_->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, kDefaultBuffer100Ns, 0, renderFmt_.get(),
                                   nullptr);
        if (FAILED(hr)) {
            renderAC_.Reset();
            return fail("render Initialize for '%s' failed 0x%08X (device busy or in exclusive mode?)",
                        outputHint.c_str(), (unsigned)hr);
        }
        REFERENCE_TIME defaultPeriod = 0, minPeriod = 0;
        if (SUCCEEDED(renderAC_->GetDevicePeriod(&defaultPeriod, &minPeriod)) && defaultPeriod > 0) {
            periodFrames_ = static_cast<uint32_t>(defaultPeriod * renderRate_ / 10000000);
        } else {
            periodFrames_ = renderRate_ / 100; // 10 ms
        }
    }

    UINT32 bufFrames = 0;
    hr = renderAC_->GetBufferSize(&bufFrames);
    renderBufFrames_ = checkedBufferFrames(hr, bufFrames, renderRate_);

    renderEvent_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    if (!renderEvent_) {
        renderAC_.Reset();
        return false;
    }
    hr = renderAC_->SetEventHandle(renderEvent_);
    if (FAILED(hr)) {
        CloseHandle(renderEvent_);
        renderEvent_ = nullptr;
        renderAC_.Reset();
        return fail("render SetEventHandle failed 0x%08X", (unsigned)hr);
    }

    hr = renderAC_->GetService(IID_PPV_ARGS(&renderSvc_));
    if (FAILED(hr) || !renderSvc_) {
        CloseHandle(renderEvent_);
        renderEvent_ = nullptr;
        renderAC_.Reset();
        return false;
    }
    // The device's play position, for measuring latency; optional.
    clockFreq_ = 0;
    framesWritten_ = 0;
    if (SUCCEEDED(renderAC_->GetService(IID_PPV_ARGS(&clock_))) && clock_) {
        if (FAILED(clock_->GetFrequency(&clockFreq_))) clockFreq_ = 0;
    }

    outputName_ = friendlyName(renderDev_.Get());
    if (outputName_.empty()) outputName_ = outputHint;

    openEndpointVolume();

    mixBuf_.resize(static_cast<size_t>(renderBufFrames_) * renderCh_);
    groupBuf_.resize(static_cast<size_t>(renderBufFrames_) * renderCh_);

    ANNI_LOGI("output", "opened '%s': %u Hz, %u ch, float", outputName_.c_str(), renderRate_, renderCh_);
    return true;
}

bool OutputMixer::Impl::start()
{
    if (running_.load()) return true;
    if (!renderAC_) return fail("cannot start '%s': device not open", outputName_.c_str());
    if (deviceLost_.load()) return false;

    stopEvent_ = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    if (!stopEvent_) return false;

    HRESULT hr = injectLoss_.exchange(false) ? AUDCLNT_E_DEVICE_INVALIDATED : renderAC_->Start();
    if (FAILED(hr)) {
        CloseHandle(stopEvent_);
        stopEvent_ = nullptr;
        if (deviceWentAway(hr)) {
            // Gone before it could start (a display's audio with the screen
            // off, a headset just disconnected): lost like an unplug while
            // playing, so the maintenance pass makes it offline and retries
            // with its back-off. Until 0.13.9 every route change tried to
            // start it again and logged an error each time.
            ANNI_LOGI("output", "'%s': the device went away before it started (0x%08X)", outputName_.c_str(),
                      (unsigned)hr);
            lastError_ = "device disconnected";
            deviceLost_.store(true);
            return false;
        }
        return fail("render Start for '%s' failed 0x%08X", outputName_.c_str(), (unsigned)hr);
    }

    started_.store(true);
    running_.store(true);
    wrote_ = false;
    thread_ = std::thread([this]() {
        log::nameThisThread(L"output");
        run();
    });
    return true;
}

void OutputMixer::Impl::stop()
{
    if (!running_.exchange(false)) return;

    if (stopEvent_) SetEvent(stopEvent_);
    if (thread_.joinable()) thread_.join();

    if (started_.load() && renderAC_) {
        renderAC_->Stop();
        renderAC_->Reset(); // drop queued audio so a later start() begins clean
        framesWritten_ = 0; // Reset() also rewinds the play position
        started_.store(false);
    }

    if (stopEvent_) {
        CloseHandle(stopEvent_);
        stopEvent_ = nullptr;
    }
    thread_ = std::thread();
    masterPeak_.store(0.0f);
    masterRms_.store(0.0f);
    bufferedMs_.store(0.0f);
    // The audio client stays open: the matrix stops an output when no group
    // feeds it and start()s the same object again when one is routed back.
}

void OutputMixer::Impl::openEndpointVolume()
{
    ComPtr<IAudioEndpointVolume> ev;
    HRESULT hr = renderDev_->Activate(__uuidof(IAudioEndpointVolume), CLSCTX_ALL, nullptr,
                                      reinterpret_cast<void**>(ev.GetAddressOf()));
    if (FAILED(hr) || !ev) {
        ANNI_LOGD("output", "'%s' has no Windows volume control (0x%08X)", outputName_.c_str(), (unsigned)hr);
        return;
    }
    ComPtr<EndpointVolumeWatcher> watcher;
    watcher.Attach(new EndpointVolumeWatcher());
    float level = 1.0f;
    BOOL mute = FALSE;
    if (FAILED(ev->GetMasterVolumeLevelScalar(&level)) || FAILED(ev->GetMute(&mute))) return;
    watcher->volume.store(level);
    watcher->muted.store(mute != FALSE);
    hr = ev->RegisterControlChangeNotify(watcher.Get());
    if (FAILED(hr)) {
        ANNI_LOGW("output", "'%s': cannot follow its Windows volume (0x%08X)", outputName_.c_str(),
                  (unsigned)hr);
        return;
    }
    endpointVolume_ = ev;
    watcher_ = watcher;
}

void OutputMixer::Impl::setMasterVolume(float v)
{
    if (!windowsVolumeLinked()) {
        masterVolume_.store(v);
        return;
    }
    const float level = std::clamp(v, 0.0f, 1.0f); // Windows' range ends at 100 %
    EnsureComInitializedOnThisThread();
    HRESULT hr = endpointVolume_->SetMasterVolumeLevelScalar(level, &kVolumeContext);
    if (SUCCEEDED(hr)) {
        watcher_->volume.store(level); // show it now, not when the notification lands
    } else {
        ANNI_LOGW("output", "'%s': setting the Windows volume failed (0x%08X)", outputName_.c_str(),
                  (unsigned)hr);
    }
}

void OutputMixer::Impl::setMasterMuted(bool muted)
{
    if (!windowsVolumeLinked()) {
        masterMuted_.store(muted);
        return;
    }
    EnsureComInitializedOnThisThread();
    HRESULT hr = endpointVolume_->SetMute(muted ? TRUE : FALSE, &kVolumeContext);
    if (SUCCEEDED(hr)) {
        watcher_->muted.store(muted);
    } else {
        ANNI_LOGW("output", "'%s': setting the Windows mute failed (0x%08X)", outputName_.c_str(),
                  (unsigned)hr);
    }
}

void OutputMixer::Impl::setWindowsVolumeLinked(bool linked)
{
    const bool was = windowsVolumeLinked();
    linkRequested_.store(linked);
    // Windows keeps its level when the link goes; the engine's own gain goes
    // back to unity so the loudness stays the same.
    if (was && !windowsVolumeLinked()) setSoftwareLevels(1.0f, false);
}

void OutputMixer::Impl::release()
{
    if (endpointVolume_ && watcher_) endpointVolume_->UnregisterControlChangeNotify(watcher_.Get());
    endpointVolume_.Reset();
    watcher_.Reset();
    if (renderEvent_) {
        CloseHandle(renderEvent_);
        renderEvent_ = nullptr;
    }
    renderSvc_.Reset();
    clock_.Reset();
    renderAC_.Reset();
    renderDev_.Reset();
    enumerator_.Reset();
}

void OutputMixer::Impl::run()
{
    DWORD taskIndex = 0;
    HANDLE avTask = AvSetMmThreadCharacteristicsW(L"Pro Audio", &taskIndex);

    HANDLE handles[2] = { stopEvent_, renderEvent_ };

    // An invalidated endpoint stops signalling, so wait with a timeout and
    // probe the client; a failing GetCurrentPadding means the device is gone.
    while (running_.load()) {
        DWORD wait = WaitForMultipleObjects(2, handles, FALSE, 1000);
        if (wait == WAIT_OBJECT_0) break;
        UINT32 padding = 0;
        HRESULT hr = renderAC_->GetCurrentPadding(&padding);
        if (injectLoss_.exchange(false)) hr = AUDCLNT_E_DEVICE_INVALIDATED;
        if (FAILED(hr)) {
            deviceLost_.store(true);
            masterPeak_.store(0.0f);
            masterRms_.store(0.0f);
            if (deviceWentAway(hr))
                ANNI_LOGI("output", "'%s': the device went away (0x%08X)", outputName_.c_str(), (unsigned)hr);
            else
                ANNI_LOGE("output", "'%s': render device lost (0x%08X)", outputName_.c_str(), (unsigned)hr);
            break;
        }
        if (wait == WAIT_OBJECT_0 + 1) processRender();
    }

    if (avTask) AvRevertMmThreadCharacteristics(avTask);
}

// The test hook of slowMixForTests(). A bus only this copy of the list still holds was
// taken off meanwhile; its inputs may be gone already.
static void waitAndCheckBuses(const std::vector<std::shared_ptr<GroupBus>>& buses, uint32_t ms)
{
    std::this_thread::sleep_for(std::chrono::milliseconds(ms));
    for (const auto& bus : buses)
        if (bus.use_count() == 1 && !bus->inputProcessors().empty())
            ANNI_LOGE("output", "test hook: a bus that was taken off still has inputs");
}

void OutputMixer::Impl::processRender()
{
    UINT32 padding = 0;
    renderAC_->GetCurrentPadding(&padding);
    // Nothing left queued: the device ran dry before this wake-up, an audible gap.
    if (padding == 0 && wrote_) noteGlitch();
    // Fill up to the latency target, not the whole buffer: whatever is queued
    // here is how late the audio comes out.
    const uint32_t setMs = latencyMs_.load();
    const UINT32 target =
        setMs ? std::max<UINT32>(setMs * renderRate_ / 1000, 2 * periodFrames_) : autoTargetFrames();
    const UINT32 fillTo = std::min(renderBufFrames_, target);
    UINT32 toWrite = fillTo > padding ? fillTo - padding : 0;
    {
        const float queued =
            1000.0f * static_cast<float>(padding + toWrite) / static_cast<float>(renderRate_);
        const float prev = bufferedMs_.load();
        bufferedMs_.store(prev == 0.0f ? queued : prev + 0.05f * (queued - prev));
    }
    if (toWrite == 0) return;

    const int64_t playAt = playTimeOfNextFrame();
    BYTE* buf = nullptr;
    if (FAILED(renderSvc_->GetBuffer(toWrite, &buf))) return;

    const size_t outSamples = static_cast<size_t>(toWrite) * renderCh_;
    std::fill_n(mixBuf_.data(), outSamples, 0.0f);

    // Snapshot the bus list. shared_ptr copies keep any bus alive that is removed
    // while we are mixing it.
    std::vector<std::shared_ptr<GroupBus>> localBuses;
    {
        std::lock_guard<std::mutex> lk(busesMutex_);
        localBuses = buses_;
    }

    if (const uint32_t ms = testMixDelayMs.load(std::memory_order_relaxed)) waitAndCheckBuses(localBuses, ms);

    float fillSum = 0.0f;
    float worstPath = 0.0f;
    int filled = 0;
    float worstPpm = 0.0f;
    for (auto& bus : localBuses) {
        if (!bus) continue;
        std::fill_n(groupBuf_.data(), outSamples, 0.0f);
        bus->mix(groupBuf_.data(), toWrite, renderCh_, playAt);
        for (size_t i = 0; i < outSamples; ++i) mixBuf_[i] += groupBuf_[i];
        worstPath = std::max(worstPath, bus->pathMs());
        if (const float f = bus->sourceFillMs(); f > 0.0f) {
            fillSum += f;
            ++filled;
            if (std::fabs(bus->driftPpm()) > std::fabs(worstPpm)) worstPpm = bus->driftPpm();
        }
    }
    sourceMs_.store(filled ? fillSum / static_cast<float>(filled) : 0.0f);
    if (worstPath > 0.0f) {
        const float prev = pathMs_.load();
        pathMs_.store(prev == 0.0f ? worstPath : prev + 0.05f * (worstPath - prev));
    } else if (filled == 0) {
        pathMs_.store(0.0f);
    }
    driftPpm_.store(worstPpm);

    // OutputMixer always initializes a 48 kHz stereo float format with
    // AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM, so the buffer is float samples.
    auto* fbuf = reinterpret_cast<float*>(buf);

    // Following Windows, the device applies the level and mute itself.
    const bool linked = windowsVolumeLinked();
    bool muted = linked ? false : masterMuted_.load();
    float vol = linked ? 1.0f : masterVolume_.load();
    float ceiling = kLimiterCeiling;

    // The sound test's signal, from its first frame in this block.
    const float* test = nullptr;
    size_t testFrames = 0;
    int ts = testState_.load(std::memory_order_acquire);
    if (ts == kTestPending) {
        testWrittenAt_.store(qpcNow100ns());
        testPlayAt_.store(playAt);
        testState_.store(kTestPlaying);
        ts = kTestPlaying;
    }
    if (ts == kTestPlaying) {
        test = testSignal_.data() + testPos_;
        testFrames = std::min<size_t>(toWrite, testSignal_.size() - testPos_);
        testPos_ += testFrames;
        if (testPos_ >= testSignal_.size()) testState_.store(kTestDone);
    }

    float maxAbs = 0.0f;
    for (size_t i = 0; i < outSamples; ++i) {
        float v = muted ? 0.0f : mixBuf_[i] * vol;
        if (test && !muted && i / renderCh_ < testFrames) v += test[i / renderCh_];
        fbuf[i] = v;
        float a = std::fabs(v);
        if (a > maxAbs) maxAbs = a;
    }

    // Brickwall limiter: if the entire buffer would exceed the ceiling,
    // scale the whole buffer down. This avoids hard-clipping distortion
    // on transient peaks while keeping the output below 0 dBFS.
    if (maxAbs > ceiling && maxAbs > 0.0f) {
        float scale = ceiling / maxAbs;
        for (size_t i = 0; i < outSamples; ++i) {
            float v = fbuf[i] * scale;
            if (v > 1.0f) v = 1.0f;
            if (v < -1.0f) v = -1.0f;
            fbuf[i] = v;
        }
    } else {
        for (size_t i = 0; i < outSamples; ++i) {
            float v = fbuf[i];
            if (v > 1.0f) v = 1.0f;
            if (v < -1.0f) v = -1.0f;
            fbuf[i] = v;
        }
    }

    float sumSq = 0.0f;
    for (size_t i = 0; i < outSamples; ++i) {
        float a = std::fabs(fbuf[i]);
        if (a > maxAbs) maxAbs = a;
        sumSq += fbuf[i] * fbuf[i];
    }

    masterPeak_.store(maxAbs);
    heldPeak_.update(maxAbs);
    masterRms_.store(outSamples > 0 ? std::sqrt(sumSq / static_cast<float>(outSamples)) : 0.0f);

    renderSvc_->ReleaseBuffer(toWrite, 0);
    framesWritten_ += toWrite;
    wrote_ = true;
}

void OutputMixer::Impl::noteGlitch()
{
    glitches_.fetch_add(1, std::memory_order_relaxed);
    if (latencyMs_.load() != 0) return; // a set latency stays as set
    if (shortPeriod_) {
        // Its buffer cannot grow: after a few glitches, give up short periods.
        if (++shortGlitches_ >= 3 && !shortFailed_.exchange(true)) shortFailedPpm_.store(0.0f);
        return;
    }
    const uint32_t next = autoPeriods_.load() + 1;
    if (next * periodFrames_ * 1000 <= OutputMixer::kAutoMaxLatencyMs * renderRate_) autoPeriods_.store(next);
}

void OutputMixer::Impl::checkRate(double positionFrames, int64_t qpc)
{
    // Some drivers do not keep time with short periods (a virtual cable here
    // played up to 4.6 % fast and drifted between windows): more than the
    // sources' clock correction can follow, so they would keep running dry.
    // Compare the device's play position with the system clock over 5 s
    // windows, after the first 2 s.
    if (shortFailed_.load()) return;
    if (rateStart_ == 0) rateStart_ = qpc;
    if (qpc - rateStart_ < 20000000) return;
    if (rateQpc0_ == 0) {
        rateQpc0_ = qpc;
        ratePos0_ = positionFrames;
        return;
    }
    const int64_t span = qpc - rateQpc0_;
    if (span < 50000000) return;
    const double rate = (positionFrames - ratePos0_) * 1e7 / static_cast<double>(span);
    const double ppm = (rate / static_cast<double>(renderRate_) - 1.0) * 1e6;
    if (std::fabs(ppm) > OutputMixer::kMaxShortPeriodPpm) {
        shortFailedPpm_.store(static_cast<float>(ppm));
        shortFailed_.store(true);
    }
    rateQpc0_ = qpc;
    ratePos0_ = positionFrames;
}

int64_t OutputMixer::Impl::playTimeOfNextFrame()
{
    // GetPosition: how far the device has played (in clockFreq_ units) and
    // when (QPC, 100 ns). The next frame written plays once everything written
    // before it has played. 0 = unknown.
    if (!clock_ || clockFreq_ == 0) return 0;
    UINT64 pos = 0;
    UINT64 qpc = 0;
    if (FAILED(clock_->GetPosition(&pos, &qpc)) || qpc == 0) return 0;
    const double played = static_cast<double>(pos) * renderRate_ / static_cast<double>(clockFreq_);
    if (shortPeriod_) checkRate(played, static_cast<int64_t>(qpc));
    const double ahead = static_cast<double>(framesWritten_) - played;
    if (ahead < 0.0) return 0;
    return static_cast<int64_t>(qpc) + static_cast<int64_t>(ahead * 1e7 / renderRate_);
}

} // namespace anniaudio::core
