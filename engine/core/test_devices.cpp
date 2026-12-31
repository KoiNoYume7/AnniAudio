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

#include "test_devices.hpp"

#include "audio_utils.hpp"
#include "log.hpp"

#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>
#include <wrl/implements.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <memory>
#include <mutex>
#include <numbers>
#include <thread>

namespace anniaudio::core::testdevices {
namespace {

using Microsoft::WRL::ClassicCom;
using Microsoft::WRL::Make;
using Microsoft::WRL::RuntimeClass;
using Microsoft::WRL::RuntimeClassFlags;

constexpr uint32_t kRate = 48000;
constexpr uint32_t kChannels = 2;
constexpr int64_t kTick100ns = 100000; // 10 ms, Windows' usual device period
constexpr size_t kKept = static_cast<size_t>(kRate) * kKeptSeconds;
constexpr size_t kMaxWaiting = 50;   // packets a recording stream holds unread
const PROPERTYKEY kFormFactorKey = { // PKEY_AudioEndpoint_FormFactor
    { 0x1da5d803, 0xd492, 0x4edd, { 0x8c, 0x23, 0xe0, 0xc0, 0xff, 0xee, 0x7f, 0x0e } },
    0
};

class Stream;

struct Device {
    std::string name;
    std::wstring id;
    bool render = true;
    uint32_t rate = kRate;
    uint32_t channels = kChannels;
    double left = 0.0, right = 0.0; // a microphone's tones, Hz
    int formFactor = 1;             // PKEY_AudioEndpoint_FormFactor
    Device* playback = nullptr;     // a cable's recording side: its playback side

    bool connected = true;
    double ppm = 0.0;
    float level = 0.25f;

    std::vector<float> tape; // an output: the last kKept frames it played
    uint64_t played = 0;     // frames, since the start
    double owed = 0.0;       // the part of a frame its clock is ahead
    size_t block = 0;        // frames played in this tick
};

// All state is behind one lock. The clock thread never holds it while waiting.
struct World {
    std::mutex mtx;
    std::condition_variable wake;     // for the clock: a stream started
    std::condition_variable serviced; // for the clock: a stream read or wrote
    std::vector<std::unique_ptr<Device>> devices;
    std::vector<Stream*> open;    // every stream there is
    std::vector<Stream*> streams; // the started ones
    std::wstring defaultRender, defaultCapture;
    int64_t now = 0; // QPC time of the current tick, 100 ns
};

std::atomic<bool> g_enabled{ false };

World& world()
{
    // Never destroyed: the clock thread uses it until the process ends.
    static World* w = new World;
    return *w;
}

HRESULT copyString(const std::wstring& s, LPWSTR* out)
{
    const size_t bytes = (s.size() + 1) * sizeof(wchar_t);
    *out = static_cast<LPWSTR>(CoTaskMemAlloc(bytes));
    if (!*out) return E_OUTOFMEMORY;
    std::memcpy(*out, s.c_str(), bytes);
    return S_OK;
}

// ---- A stream: what IAudioClient and its services do -------------------------

class Stream : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IAudioClient, IAudioRenderClient,
                                   IAudioCaptureClient, IAudioClock> {
public:
    explicit Stream(Device* d) : dev_(d)
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        gone_ = !d->connected;
        world().open.push_back(this);
    }
    ~Stream() override
    {
        Stop();
        std::lock_guard<std::mutex> lk(world().mtx);
        std::erase(world().open, this);
    }

    // ---- IAudioClient ----
    STDMETHODIMP Initialize(AUDCLNT_SHAREMODE mode, DWORD flags, REFERENCE_TIME buffer, REFERENCE_TIME,
                            const WAVEFORMATEX* fmt, LPCGUID) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        if (rate_) return AUDCLNT_E_ALREADY_INITIALIZED;
        if (mode != AUDCLNT_SHAREMODE_SHARED || !fmt || !isFloatWfx(fmt)) return AUDCLNT_E_UNSUPPORTED_FORMAT;
        const bool loopback = (flags & AUDCLNT_STREAMFLAGS_LOOPBACK) != 0;
        if (loopback && !dev_->render) return AUDCLNT_E_WRONG_ENDPOINT_TYPE;
        const bool standard = fmt->nSamplesPerSec == kRate && fmt->nChannels == kChannels;
        const bool native = fmt->nSamplesPerSec == dev_->rate && fmt->nChannels == dev_->channels;
        if (!standard && !native) return AUDCLNT_E_UNSUPPORTED_FORMAT;
        capture_ = loopback || !dev_->render;
        tap_ = loopback ? dev_ : dev_->playback;
        rate_ = fmt->nSamplesPerSec;
        channels_ = fmt->nChannels;
        const auto wanted = static_cast<UINT32>(buffer * rate_ / 10000000);
        bufferFrames_ = std::max<UINT32>(wanted, 2 * rate_ / 100);
        return S_OK;
    }
    STDMETHODIMP GetBufferSize(UINT32* frames) override
    {
        *frames = bufferFrames_;
        return rate_ ? S_OK : AUDCLNT_E_NOT_INITIALIZED;
    }
    STDMETHODIMP GetStreamLatency(REFERENCE_TIME* t) override
    {
        *t = 0;
        return S_OK;
    }
    STDMETHODIMP GetCurrentPadding(UINT32* frames) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        *frames = static_cast<UINT32>(queue_.size() / kChannels);
        return S_OK;
    }
    STDMETHODIMP IsFormatSupported(AUDCLNT_SHAREMODE, const WAVEFORMATEX* fmt,
                                   WAVEFORMATEX** closest) override
    {
        if (closest) *closest = nullptr;
        const bool ok =
            fmt && isFloatWfx(fmt) && fmt->nSamplesPerSec == dev_->rate && fmt->nChannels == dev_->channels;
        return ok ? S_OK : AUDCLNT_E_UNSUPPORTED_FORMAT;
    }
    STDMETHODIMP GetMixFormat(WAVEFORMATEX** fmt) override
    {
        WAVEFORMATEX plain{};
        plain.nChannels = static_cast<WORD>(dev_->channels);
        plain.nSamplesPerSec = dev_->rate;
        *fmt = makeFloatFormat(&plain).release();
        return *fmt ? S_OK : E_OUTOFMEMORY;
    }
    STDMETHODIMP GetDevicePeriod(REFERENCE_TIME* normal, REFERENCE_TIME* shortest) override
    {
        if (normal) *normal = kTick100ns;
        if (shortest) *shortest = kTick100ns;
        return S_OK;
    }
    STDMETHODIMP Start() override
    {
        World& w = world();
        std::lock_guard<std::mutex> lk(w.mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        if (!rate_) return AUDCLNT_E_NOT_INITIALIZED;
        if (!event_) return AUDCLNT_E_EVENTHANDLE_NOT_SET;
        if (started_) return AUDCLNT_E_NOT_STOPPED;
        started_ = true;
        busy_ = false;
        w.streams.push_back(this);
        w.wake.notify_all();
        return S_OK;
    }
    STDMETHODIMP Stop() override
    {
        World& w = world();
        std::lock_guard<std::mutex> lk(w.mtx);
        if (!started_) return S_FALSE;
        started_ = false;
        std::erase(w.streams, this);
        w.serviced.notify_all();
        return S_OK;
    }
    STDMETHODIMP Reset() override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        queue_.clear();
        packets_.clear();
        position_ = 0;
        return S_OK;
    }
    STDMETHODIMP SetEventHandle(HANDLE h) override
    {
        event_ = h;
        return S_OK;
    }
    STDMETHODIMP GetService(REFIID riid, void** out) override
    {
        const bool ok = riid == __uuidof(IAudioClock) ||
                        riid == (capture_ ? __uuidof(IAudioCaptureClient) : __uuidof(IAudioRenderClient));
        *out = nullptr;
        return ok ? QueryInterface(riid, out) : E_NOINTERFACE;
    }

    // ---- IAudioRenderClient ----
    STDMETHODIMP GetBuffer(UINT32 frames, BYTE** data) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        if (frames + queue_.size() / kChannels > bufferFrames_) return AUDCLNT_E_BUFFER_TOO_LARGE;
        out_.assign(static_cast<size_t>(frames) * kChannels, 0.0f);
        *data = reinterpret_cast<BYTE*>(out_.data());
        return S_OK;
    }
    STDMETHODIMP ReleaseBuffer(UINT32 frames, DWORD flags) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        const size_t n = std::min(out_.size(), static_cast<size_t>(frames) * kChannels);
        if (flags & AUDCLNT_BUFFERFLAGS_SILENT) std::fill(out_.begin(), out_.end(), 0.0f);
        queue_.insert(queue_.end(), out_.begin(), out_.begin() + static_cast<ptrdiff_t>(n));
        done();
        return S_OK;
    }

    // ---- IAudioCaptureClient ----
    STDMETHODIMP GetBuffer(BYTE** data, UINT32* frames, DWORD* flags, UINT64* position, UINT64* qpc) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        *frames = 0;
        *flags = 0;
        if (packets_.empty()) return AUDCLNT_S_BUFFER_EMPTY;
        const Packet& p = packets_.front();
        *data = reinterpret_cast<BYTE*>(const_cast<float*>(p.samples.data()));
        *frames = static_cast<UINT32>(p.samples.size() / channels_);
        if (position) *position = p.position;
        if (qpc) *qpc = static_cast<UINT64>(p.at);
        return S_OK;
    }
    STDMETHODIMP ReleaseBuffer(UINT32 frames) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        if (frames && !packets_.empty()) packets_.pop_front();
        if (packets_.empty()) done();
        return S_OK;
    }
    STDMETHODIMP GetNextPacketSize(UINT32* frames) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        *frames = packets_.empty() ? 0 : static_cast<UINT32>(packets_.front().samples.size() / channels_);
        return S_OK;
    }

    // ---- IAudioClock ----
    STDMETHODIMP GetFrequency(UINT64* f) override
    {
        *f = kRate;
        return S_OK;
    }
    STDMETHODIMP GetPosition(UINT64* position, UINT64* qpc) override
    {
        World& w = world();
        std::lock_guard<std::mutex> lk(w.mtx);
        if (gone_) return AUDCLNT_E_DEVICE_INVALIDATED;
        *position = position_;
        if (qpc) *qpc = static_cast<UINT64>(w.now);
        return S_OK;
    }
    STDMETHODIMP GetCharacteristics(DWORD* c) override
    {
        *c = 0;
        return S_OK;
    }

    // ---- For the clock and for unplugging, with the lock held ----
    Device* device() const { return dev_; }
    bool capture() const { return capture_; }
    bool waitingFor() const { return started_ && busy_ && !slow_ && !gone_; }
    void unplugged() { gone_ = true; } // for good: a new stream is needed, as in Windows
    bool isGone() const { return gone_; }

    // An output plays its next block on top of `mix` (what it has of it).
    void play(float* mix, size_t frames)
    {
        const size_t n = std::min(queue_.size(), frames * kChannels);
        for (size_t i = 0; i < n; ++i) mix[i] += queue_[i];
        queue_.erase(queue_.begin(), queue_.begin() + static_cast<ptrdiff_t>(n));
        position_ += n / kChannels;
    }

    // A recording stream gets its next packet, recorded in the last 10 ms.
    void record(int64_t now)
    {
        Packet p;
        p.position = position_;
        p.at = now - kTick100ns;
        if (tap_) {
            // The last block the output played, from its tape.
            for (size_t f = tap_->block; f > 0; --f) {
                const size_t at = static_cast<size_t>((tap_->played - f) % kKept) * kChannels;
                p.samples.push_back(tap_->tape[at]);
                p.samples.push_back(tap_->tape[at + 1]);
            }
        } else {
            owed_ += rate_ / 100.0 * (1.0 + dev_->ppm / 1e6);
            const auto frames = static_cast<size_t>(owed_);
            owed_ -= static_cast<double>(frames);
            const auto tone = [&](double hz, uint64_t n) {
                const double turns = hz * static_cast<double>(n) / rate_;
                return dev_->level *
                       static_cast<float>(std::sin(2.0 * std::numbers::pi * (turns - std::floor(turns))));
            };
            for (size_t f = 0; f < frames; ++f) {
                p.samples.push_back(tone(dev_->left, position_ + f));
                if (channels_ == 2) p.samples.push_back(tone(dev_->right, position_ + f));
            }
        }
        if (p.samples.empty()) return;
        position_ += p.samples.size() / channels_;
        packets_.push_back(std::move(p));
        if (packets_.size() > kMaxWaiting) packets_.pop_front(); // nobody reads: as Windows, drop
    }

    void signal()
    {
        busy_ = true;
        SetEvent(event_);
    }
    // It did not answer in time: do not wait for it again until it does.
    void tooSlow() { slow_ = true; }

private:
    struct Packet {
        std::vector<float> samples;
        uint64_t position = 0;
        int64_t at = 0;
    };

    void done()
    {
        busy_ = slow_ = false;
        world().serviced.notify_all();
    }

    Device* dev_;
    Device* tap_ = nullptr; // records what this output plays
    HANDLE event_ = nullptr;
    uint32_t rate_ = 0, channels_ = 0;
    UINT32 bufferFrames_ = 0;
    bool capture_ = false;
    bool gone_ = false;
    bool started_ = false;
    bool busy_ = false; // signalled, not read or written since
    bool slow_ = false;
    std::vector<float> queue_; // an output: written, not played yet
    std::vector<float> out_;   // the block being written
    std::deque<Packet> packets_;
    uint64_t position_ = 0; // frames played or recorded
    double owed_ = 0.0;
};

// ---- The clock ---------------------------------------------------------------

void waitForServiced(std::unique_lock<std::mutex>& lk)
{
    World& w = world();
    const auto waiting = [&] {
        return std::any_of(w.streams.begin(), w.streams.end(), [](Stream* s) { return s->waitingFor(); });
    };
    if (w.serviced.wait_for(lk, std::chrono::milliseconds(500), [&] { return !waiting(); })) return;
    for (Stream* s : w.streams)
        if (s->waitingFor()) s->tooSlow();
}

void tick(std::unique_lock<std::mutex>& lk)
{
    World& w = world();
    w.now = qpcNow100ns();
    std::vector<float> mix;
    for (auto& d : w.devices) {
        if (!d->render) continue;
        d->owed += kRate / 100.0 * (1.0 + d->ppm / 1e6);
        d->block = static_cast<size_t>(d->owed);
        d->owed -= static_cast<double>(d->block);
        mix.assign(d->block * kChannels, 0.0f);
        for (Stream* s : w.streams)
            if (s->device() == d.get() && !s->capture() && !s->isGone()) s->play(mix.data(), d->block);
        for (size_t f = 0; f < d->block; ++f, ++d->played) {
            const size_t at = static_cast<size_t>(d->played % kKept) * kChannels;
            d->tape[at] = mix[f * kChannels];
            d->tape[at + 1] = mix[f * kChannels + 1];
        }
    }
    // First everything recorded reaches the engine, then the outputs ask for
    // their next block: always in this order, so a run can be repeated.
    for (const bool capture : { true, false }) {
        for (Stream* s : w.streams) {
            if (s->capture() != capture || s->isGone()) continue;
            if (capture) s->record(w.now);
            s->signal();
        }
        waitForServiced(lk);
    }
}

void clockLoop()
{
    log::nameThisThread(L"test devices");
    World& w = world();
    HANDLE timer =
        CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    int64_t next = qpcNow100ns();
    for (;;) {
        {
            std::unique_lock<std::mutex> lk(w.mtx);
            w.wake.wait(lk, [&] { return !w.streams.empty(); });
            tick(lk);
        }
        // Late: go on from here. Catching up would play faster than the
        // engine can write.
        next = std::max(next + kTick100ns, qpcNow100ns());
        LARGE_INTEGER due;
        due.QuadPart = -std::max<int64_t>(next - qpcNow100ns(), 1);
        if (timer && SetWaitableTimer(timer, &due, 0, nullptr, nullptr, FALSE))
            WaitForSingleObject(timer, 100);
        else
            Sleep(10);
    }
}

// ---- The device list ---------------------------------------------------------

class Properties : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IPropertyStore> {
public:
    explicit Properties(const Device* d) : dev_(d) {}
    STDMETHODIMP GetCount(DWORD* n) override
    {
        *n = 0;
        return S_OK;
    }
    STDMETHODIMP GetAt(DWORD, PROPERTYKEY*) override { return E_INVALIDARG; }
    STDMETHODIMP GetValue(REFPROPERTYKEY key, PROPVARIANT* v) override
    {
        PropVariantInit(v);
        if (key == PKEY_Device_FriendlyName) {
            v->vt = VT_LPWSTR;
            return copyString(utf8ToWide(dev_->name), &v->pwszVal);
        }
        if (key == kFormFactorKey) {
            v->vt = VT_UI4;
            v->ulVal = static_cast<ULONG>(dev_->formFactor);
        }
        return S_OK;
    }
    STDMETHODIMP SetValue(REFPROPERTYKEY, REFPROPVARIANT) override { return STG_E_ACCESSDENIED; }
    STDMETHODIMP Commit() override { return S_OK; }

private:
    const Device* dev_;
};

class DeviceObject : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IMMDevice> {
public:
    explicit DeviceObject(Device* d) : dev_(d) {}
    STDMETHODIMP Activate(REFIID riid, DWORD, PROPVARIANT*, void** out) override
    {
        *out = nullptr;
        // No volume control and no app sessions: like a device without them.
        if (riid != __uuidof(IAudioClient)) return E_NOINTERFACE;
        auto s = Make<Stream>(dev_);
        return s ? s.CopyTo(riid, out) : E_OUTOFMEMORY;
    }
    STDMETHODIMP OpenPropertyStore(DWORD, IPropertyStore** out) override
    {
        return Make<Properties>(dev_).CopyTo(out);
    }
    STDMETHODIMP GetId(LPWSTR* id) override { return copyString(dev_->id, id); }
    STDMETHODIMP GetState(DWORD* state) override
    {
        std::lock_guard<std::mutex> lk(world().mtx);
        *state = dev_->connected ? DEVICE_STATE_ACTIVE : DEVICE_STATE_UNPLUGGED;
        return S_OK;
    }

private:
    Device* dev_;
};

class Collection : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IMMDeviceCollection> {
public:
    explicit Collection(std::vector<Device*> d) : devices_(std::move(d)) {}
    STDMETHODIMP GetCount(UINT* n) override
    {
        *n = static_cast<UINT>(devices_.size());
        return S_OK;
    }
    STDMETHODIMP Item(UINT i, IMMDevice** out) override
    {
        *out = nullptr;
        return i < devices_.size() ? Make<DeviceObject>(devices_[i]).CopyTo(out) : E_INVALIDARG;
    }

private:
    std::vector<Device*> devices_;
};

class Enumerator : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IMMDeviceEnumerator> {
public:
    STDMETHODIMP EnumAudioEndpoints(EDataFlow flow, DWORD, IMMDeviceCollection** out) override
    {
        std::vector<Device*> found;
        {
            std::lock_guard<std::mutex> lk(world().mtx);
            for (auto& d : world().devices)
                if (d->connected && (flow == eAll || d->render == (flow == eRender)))
                    found.push_back(d.get());
        }
        return Make<Collection>(std::move(found)).CopyTo(out);
    }
    STDMETHODIMP GetDefaultAudioEndpoint(EDataFlow flow, ERole, IMMDevice** out) override
    {
        std::wstring id;
        {
            std::lock_guard<std::mutex> lk(world().mtx);
            const bool render = flow == eRender;
            const auto& wanted = render ? world().defaultRender : world().defaultCapture;
            // Unplugged: Windows moves on to another device, too.
            for (auto& d : world().devices)
                if (d->render == render && d->connected && (id.empty() || d->id == wanted)) id = d->id;
        }
        return GetDevice(id.c_str(), out);
    }
    STDMETHODIMP GetDevice(LPCWSTR id, IMMDevice** out) override
    {
        *out = nullptr;
        for (auto& d : world().devices) {
            std::unique_lock<std::mutex> lk(world().mtx);
            if (d->id != id || !d->connected) continue;
            lk.unlock();
            return Make<DeviceObject>(d.get()).CopyTo(out);
        }
        return E_NOTFOUND;
    }
    STDMETHODIMP RegisterEndpointNotificationCallback(IMMNotificationClient*) override { return S_OK; }
    STDMETHODIMP UnregisterEndpointNotificationCallback(IMMNotificationClient*) override { return S_OK; }
};

void add(const char* name, bool render, int formFactor, uint32_t rate, uint32_t channels, double left,
         double right)
{
    World& w = world();
    auto d = std::make_unique<Device>();
    d->name = name;
    d->id = L"{test}." + std::to_wstring(w.devices.size());
    d->render = render;
    d->formFactor = formFactor;
    d->rate = rate;
    d->channels = channels;
    d->left = left;
    d->right = right;
    if (render) d->tape.assign(kKept * kChannels, 0.0f);
    w.devices.push_back(std::move(d));
}

} // namespace

void enable()
{
    if (g_enabled.exchange(true)) return;
    add("Test Speakers", true, 1, kRate, 2, 0, 0);
    add("Test Headphones", true, 3, kRate, 2, 0, 0);
    add(kCable, true, 2, kRate, 2, 0, 0);
    add("Test Mic", false, 4, kRate, 2, 440, 660);
    add("Test Voice", false, 4, 44100, 1, 1000, 0);
    add(kCable, false, 2, kRate, 2, 0, 0);
    World& w = world();
    w.devices[5]->playback = w.devices[2].get();
    w.defaultRender = w.devices[0]->id;
    w.defaultCapture = w.devices[3]->id;
    std::thread(clockLoop).detach(); // until the process ends
}

bool enabled()
{
    return g_enabled.load();
}

Microsoft::WRL::ComPtr<IMMDeviceEnumerator> enumerator()
{
    return Make<Enumerator>();
}

bool setDefault(const std::string& id)
{
    World& w = world();
    const std::wstring wanted = utf8ToWide(id);
    std::lock_guard<std::mutex> lk(w.mtx);
    for (auto& d : w.devices) {
        if (d->id != wanted) continue;
        (d->render ? w.defaultRender : w.defaultCapture) = wanted;
        return true;
    }
    return false;
}

bool change(const std::string& name, const Change& c)
{
    World& w = world();
    std::lock_guard<std::mutex> lk(w.mtx);
    bool found = false;
    for (auto& d : w.devices) { // both sides of the cable
        if (d->name != name) continue;
        found = true;
        if (c.ppm) d->ppm = *c.ppm;
        if (c.level) d->level = *c.level;
        if (!c.connected || *c.connected == d->connected) continue;
        d->connected = *c.connected;
        if (!d->connected)
            for (Stream* s : w.open)
                if (s->device() == d.get()) s->unplugged();
    }
    w.serviced.notify_all();
    return found;
}

bool recording(const std::string& name, size_t frames, std::vector<float>& out, uint64_t& total)
{
    World& w = world();
    std::lock_guard<std::mutex> lk(w.mtx);
    for (auto& d : w.devices) {
        if (!d->render || d->name != name) continue;
        total = d->played;
        const auto n = std::min<uint64_t>({ frames, kKept, d->played });
        out.clear();
        out.reserve(static_cast<size_t>(n) * kChannels);
        for (uint64_t f = d->played - n; f < d->played; ++f) {
            const size_t at = static_cast<size_t>(f % kKept) * kChannels;
            out.push_back(d->tape[at]);
            out.push_back(d->tape[at + 1]);
        }
        return true;
    }
    return false;
}

} // namespace anniaudio::core::testdevices
