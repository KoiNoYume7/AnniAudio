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

#include "audio_utils.hpp"
#include "log.hpp"
#include "process_utils.hpp"
#include "test_devices.hpp"

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <unordered_map>

#include <audiopolicy.h>
#include <audioclientactivationparams.h>
#include <objidl.h>
#include <tlhelp32.h>

#pragma comment(lib, "mmdevapi.lib")
#pragma comment(lib, "ole32.lib")

namespace anniaudio::core {

const GUID KSCONST_SUBTYPE_IEEE_FLOAT = {
    0x00000003, 0x0000, 0x0010, { 0x80, 0x00, 0x00, 0xaa, 0x00, 0x38, 0x9b, 0x71 }
};
const GUID KSCONST_SUBTYPE_PCM = {
    0x00000001, 0x0000, 0x0010, { 0x80, 0x00, 0x00, 0xaa, 0x00, 0x38, 0x9b, 0x71 }
};

std::string wideToUtf8(const wchar_t* w)
{
    if (!w) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 0) return {};
    std::string s(n - 1, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w, -1, s.data(), n, nullptr, nullptr);
    return s;
}

std::wstring utf8ToWide(const std::string& s)
{
    if (s.empty()) return {};
    int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, nullptr, 0);
    if (n <= 0) return {};
    std::wstring w(n - 1, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, w.data(), n);
    return w;
}

HRESULT createDeviceEnumerator(ComPtr<IMMDeviceEnumerator>& enumerator)
{
    if (testdevices::enabled()) {
        enumerator = testdevices::enumerator();
        return S_OK;
    }
    return CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                            IID_PPV_ARGS(enumerator.ReleaseAndGetAddressOf()));
}

std::string friendlyName(IMMDevice* dev)
{
    ComPtr<IPropertyStore> props;
    if (FAILED(dev->OpenPropertyStore(STGM_READ, &props))) return {};
    PROPVARIANT pv;
    PropVariantInit(&pv);
    props->GetValue(PKEY_Device_FriendlyName, &pv);
    std::string name = (pv.vt == VT_LPWSTR) ? wideToUtf8(pv.pwszVal) : std::string{};
    PropVariantClear(&pv);
    return name;
}

namespace {
// PKEY_AudioEndpoint_FormFactor and PKEY_Device_EnumeratorName, spelled out
// (the SDK's need INITGUID in exactly one translation unit).
const PROPERTYKEY kFormFactorKey = {
    { 0x1da5d803, 0xd492, 0x4edd, { 0x8c, 0x23, 0xe0, 0xc0, 0xff, 0xee, 0x7f, 0x0e } }, 0
};
const PROPERTYKEY kEnumeratorKey = {
    { 0xa45c254e, 0xdf1c, 0x4efd, { 0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0 } }, 24
};

void endpointDetails(IMMDevice* dev, EndpointInfo& info)
{
    ComPtr<IPropertyStore> props;
    if (FAILED(dev->OpenPropertyStore(STGM_READ, &props))) return;
    PROPVARIANT pv;
    PropVariantInit(&pv);
    if (SUCCEEDED(props->GetValue(kFormFactorKey, &pv)) && pv.vt == VT_UI4)
        info.formFactor = static_cast<int>(pv.ulVal);
    PropVariantClear(&pv);
    if (SUCCEEDED(props->GetValue(kEnumeratorKey, &pv)) && pv.vt == VT_LPWSTR)
        info.enumerator = wideToUtf8(pv.pwszVal);
    PropVariantClear(&pv);
}
} // namespace

bool nameContains(const std::string& hay, const std::string& needle)
{
    if (needle.empty()) return true;
    return std::search(hay.begin(), hay.end(), needle.begin(), needle.end(), [](char a, char b) {
               return std::tolower((unsigned char)a) == std::tolower((unsigned char)b);
           }) != hay.end();
}

bool isFloatWfx(const WAVEFORMATEX* wfx)
{
    if (!wfx) return false;
    if (wfx->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) return true;
    if (wfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE &&
        wfx->cbSize >= sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX)) {
        auto wfex = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wfx);
        return IsEqualGUID(wfex->SubFormat, KSCONST_SUBTYPE_IEEE_FLOAT);
    }
    return false;
}

bool isPcm16Wfx(const WAVEFORMATEX* wfx)
{
    if (!wfx) return false;
    if (wfx->wFormatTag == WAVE_FORMAT_PCM) return wfx->wBitsPerSample == 16;
    if (wfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE &&
        wfx->cbSize >= sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX)) {
        auto wfex = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(wfx);
        return IsEqualGUID(wfex->SubFormat, KSCONST_SUBTYPE_PCM) && wfex->Format.wBitsPerSample == 16;
    }
    return false;
}

WfxPtr makeFloatFormat(const WAVEFORMATEX* mix)
{
    if (!mix) return nullptr;
    auto* wfex = reinterpret_cast<WAVEFORMATEXTENSIBLE*>(CoTaskMemAlloc(sizeof(WAVEFORMATEXTENSIBLE)));
    if (!wfex) return nullptr;

    WORD ch = mix->nChannels;
    DWORD rate = mix->nSamplesPerSec;
    WORD bytes = ch * sizeof(float);

    wfex->Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
    wfex->Format.nChannels = ch;
    wfex->Format.nSamplesPerSec = rate;
    wfex->Format.nAvgBytesPerSec = rate * bytes;
    wfex->Format.nBlockAlign = bytes;
    wfex->Format.wBitsPerSample = 32;
    wfex->Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
    wfex->Samples.wValidBitsPerSample = 32;
    wfex->dwChannelMask = (ch == 1) ? SPEAKER_FRONT_CENTER : (SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT);
    wfex->SubFormat = KSCONST_SUBTYPE_IEEE_FLOAT;

    return WfxPtr(reinterpret_cast<WAVEFORMATEX*>(wfex));
}

uint32_t chooseShortPeriod(uint32_t defaultFrames, uint32_t fundamental, uint32_t minFrames,
                           uint32_t maxFrames)
{
    if (fundamental == 0 || minFrames == 0 || minFrames >= defaultFrames) return 0;
    uint32_t p = std::max(minFrames, kShortPeriodFrames);
    p = (p + fundamental - 1) / fundamental * fundamental;
    if (p > maxFrames) p = maxFrames / fundamental * fundamental;
    if (p < minFrames || p >= defaultFrames) return 0;
    return p;
}

uint32_t initShortPeriod(IAudioClient* client, const WAVEFORMATEX* fmt, DWORD flags)
{
    ComPtr<IAudioClient3> ac3;
    if (!client || !fmt || FAILED(client->QueryInterface(IID_PPV_ARGS(&ac3)))) return 0;
    UINT32 def = 0, fund = 0, mn = 0, mx = 0;
    if (FAILED(ac3->GetSharedModeEnginePeriod(fmt, &def, &fund, &mn, &mx))) return 0;
    const uint32_t period = chooseShortPeriod(def, fund, mn, mx);
    if (period == 0) return 0;
    if (FAILED(ac3->InitializeSharedAudioStream(flags, period, fmt, nullptr))) return 0;
    // Another client may have set the device's period already: report the one in use.
    WAVEFORMATEX* cur = nullptr;
    UINT32 now = 0;
    if (SUCCEEDED(ac3->GetCurrentSharedModeEnginePeriod(&cur, &now)) && now > 0) {
        CoTaskMemFree(cur);
        return now;
    }
    return period;
}

WfxPtr tryForceFloat(IAudioClient* client, const WAVEFORMATEX* mix)
{
    WfxPtr floatFmt = makeFloatFormat(mix);
    if (!floatFmt || !client) return nullptr;

    WAVEFORMATEX* closest = nullptr;
    HRESULT hr = client->IsFormatSupported(AUDCLNT_SHAREMODE_SHARED, floatFmt.get(), &closest);

    if (hr == S_OK) {
        return floatFmt;
    }
    if (hr == S_FALSE && closest && isFloatWfx(closest)) {
        return WfxPtr(closest);
    }
    if (closest) CoTaskMemFree(closest);
    return nullptr;
}

ComPtr<IMMDevice> findDevice(IMMDeviceEnumerator* enumerator, EDataFlow flow, const std::string& hint)
{
    ComPtr<IMMDevice> result;
    if (hint.empty()) {
        enumerator->GetDefaultAudioEndpoint(flow, eConsole, &result);
        return result;
    }
    ComPtr<IMMDeviceCollection> col;
    if (FAILED(enumerator->EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, &col))) return result;
    UINT count = 0;
    col->GetCount(&count);
    for (UINT i = 0; i < count; ++i) {
        ComPtr<IMMDevice> dev;
        if (SUCCEEDED(col->Item(i, &dev)) && nameContains(friendlyName(dev.Get()), hint)) {
            result = dev;
            break;
        }
    }
    return result;
}

ComPtr<IMMDevice> findAnyDevice(IMMDeviceEnumerator* enumerator, const std::string& hint,
                                EDataFlow* foundFlow)
{
    ComPtr<IMMDevice> renderDev;
    ComPtr<IMMDevice> captureDev;
    EDataFlow flows[2] = { eRender, eCapture };
    for (EDataFlow flow : flows) {
        ComPtr<IMMDeviceCollection> col;
        if (FAILED(enumerator->EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, &col))) continue;
        UINT count = 0;
        col->GetCount(&count);
        for (UINT i = 0; i < count; ++i) {
            ComPtr<IMMDevice> dev;
            if (SUCCEEDED(col->Item(i, &dev)) && nameContains(friendlyName(dev.Get()), hint)) {
                if (flow == eRender)
                    renderDev = dev;
                else
                    captureDev = dev;
                break;
            }
        }
    }
    if (captureDev && renderDev) {
        ANNI_LOGW("devices", "name '%s' matches both render and capture endpoints. Using capture.",
                  hint.c_str());
        *foundFlow = eCapture;
        return captureDev;
    }
    if (captureDev) {
        *foundFlow = eCapture;
        return captureDev;
    }
    if (renderDev) {
        *foundFlow = eRender;
        return renderDev;
    }
    *foundFlow = eAll;
    return nullptr;
}

void EnsureComInitializedOnThisThread()
{
    thread_local bool initialized = false;
    if (initialized) return;
    const HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    // RPC_E_CHANGED_MODE: somebody else set COM up on this thread, which is fine.
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE)
        ANNI_LOGW("audio", "CoInitializeEx failed 0x%08X", static_cast<unsigned>(hr));
    initialized = true;
}

namespace {

class ProcessLoopbackActivationHandler : public IActivateAudioInterfaceCompletionHandler,
                                         public IAgileObject {
public:
    ProcessLoopbackActivationHandler() : m_ref(1), m_event(CreateEvent(nullptr, FALSE, FALSE, nullptr)) {}
    ~ProcessLoopbackActivationHandler()
    {
        if (m_event) CloseHandle(m_event);
    }

    HANDLE eventHandle() const { return m_event; }
    HRESULT result() const { return m_result; }
    IAudioClient* client() const { return m_client.Get(); }

    STDMETHOD(QueryInterface)(REFIID riid, void** ppv) override
    {
        if (IsEqualIID(riid, IID_IUnknown) ||
            IsEqualIID(riid, __uuidof(IActivateAudioInterfaceCompletionHandler))) {
            *ppv = static_cast<IActivateAudioInterfaceCompletionHandler*>(this);
        } else if (IsEqualIID(riid, IID_IAgileObject)) {
            *ppv = static_cast<IAgileObject*>(this);
        } else {
            *ppv = nullptr;
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }

    STDMETHOD_(ULONG, AddRef)() override { return InterlockedIncrement(&m_ref); }
    STDMETHOD_(ULONG, Release)() override
    {
        ULONG c = InterlockedDecrement(&m_ref);
        if (c == 0) delete this;
        return c;
    }

    STDMETHOD(ActivateCompleted)(IActivateAudioInterfaceAsyncOperation* operation) override
    {
        m_result = E_FAIL;
        if (!operation) {
            SetEvent(m_event);
            return S_OK;
        }
        HRESULT hrActivate = E_UNEXPECTED;
        ComPtr<IUnknown> punk;
        HRESULT hr = operation->GetActivateResult(&hrActivate, &punk);
        if (SUCCEEDED(hr) && SUCCEEDED(hrActivate) && punk) {
            punk.As(&m_client);
            m_result = m_client ? S_OK : E_NOINTERFACE;
        } else {
            m_result = FAILED(hrActivate) ? hrActivate : hr;
        }
        SetEvent(m_event);
        return S_OK;
    }

private:
    volatile LONG m_ref;
    HANDLE m_event;
    HRESULT m_result = E_FAIL;
    ComPtr<IAudioClient> m_client;
};

} // namespace

ComPtr<IAudioClient> activateProcessLoopbackClient(uint32_t pid, DWORD timeoutMs)
{
    EnsureComInitializedOnThisThread();

    AUDIOCLIENT_ACTIVATION_PARAMS params = {};
    params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
    params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;
    params.ProcessLoopbackParams.TargetProcessId = pid;

    PROPVARIANT pv;
    PropVariantInit(&pv);
    pv.vt = VT_BLOB;
    pv.blob.cbSize = sizeof(params);
    pv.blob.pBlobData = reinterpret_cast<BYTE*>(&params);

    ComPtr<ProcessLoopbackActivationHandler> handler;
    handler.Attach(new ProcessLoopbackActivationHandler());

    ComPtr<IActivateAudioInterfaceAsyncOperation> asyncOp;
    HRESULT hr = ActivateAudioInterfaceAsync(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, __uuidof(IAudioClient),
                                             &pv, handler.Get(), &asyncOp);
    if (FAILED(hr)) {
        ANNI_LOGW("devices", "ActivateAudioInterfaceAsync failed 0x%08X", (unsigned)hr);
        return nullptr;
    }

    DWORD wait = WaitForSingleObject(handler->eventHandle(), timeoutMs);
    if (wait != WAIT_OBJECT_0) {
        ANNI_LOGW("devices", "Timeout waiting for process loopback activation (pid %u)", pid);
        return nullptr;
    }

    hr = handler->result();
    if (FAILED(hr) || !handler->client()) {
        ANNI_LOGW("devices", "Process loopback activation failed for pid %u: 0x%08X", pid, (unsigned)hr);
        return nullptr;
    }

    ComPtr<IAudioClient> client;
    client.Attach(handler->client());
    client->AddRef();
    return client;
}

bool initProcessLoopbackFormat(WAVEFORMATEXTENSIBLE& wfex)
{
    wfex.Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
    wfex.Format.nChannels = 2;
    wfex.Format.nSamplesPerSec = 48000;
    wfex.Format.wBitsPerSample = 32;
    wfex.Format.nBlockAlign = wfex.Format.nChannels * sizeof(float);
    wfex.Format.nAvgBytesPerSec = wfex.Format.nSamplesPerSec * wfex.Format.nBlockAlign;
    wfex.Format.cbSize = sizeof(WAVEFORMATEXTENSIBLE) - sizeof(WAVEFORMATEX);
    wfex.Samples.wValidBitsPerSample = 32;
    wfex.dwChannelMask = SPEAKER_FRONT_LEFT | SPEAKER_FRONT_RIGHT;
    wfex.SubFormat = KSCONST_SUBTYPE_IEEE_FLOAT;
    return true;
}

std::string resolveHrtfPath(const std::string& userPath)
{
    auto exists = [](const std::string& p) {
        DWORD a = GetFileAttributesA(p.c_str());
        return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
    };
    // Relative paths are tried against the working directory, the exe's
    // directory and the repo root (<root>/build/bin/<Config>/route_cli.exe), so
    // they work no matter where the mixer was started from (e.g. autostart).
    std::vector<std::string> bases{ "" };
    char rootEnv[MAX_PATH] = { 0 };
    if (GetEnvironmentVariableA("ANNI_ROOT", rootEnv, MAX_PATH) > 0)
        bases.push_back(std::string(rootEnv) + "/");
    char exePath[MAX_PATH] = { 0 };
    if (GetModuleFileNameA(nullptr, exePath, MAX_PATH) > 0) {
        std::string dir(exePath);
        size_t slash = dir.find_last_of("\\/");
        if (slash != std::string::npos) dir.resize(slash);
        bases.push_back(dir + "/");
        bases.push_back(dir + "/../../../");
    }
    auto find = [&](const std::string& p) -> std::string {
        if (p.empty()) return {};
        if (exists(p)) return p;
        bool absolute = p.size() > 1 && (p[1] == ':' || p[0] == '\\' || p[0] == '/');
        if (absolute) return {};
        for (size_t i = 1; i < bases.size(); ++i) {
            if (exists(bases[i] + p)) return bases[i] + p;
        }
        return {};
    };

    if (!userPath.empty()) {
        if (auto hit = find(userPath); !hit.empty()) return hit;
        ANNI_LOGW("devices", "HRTF '%s' not found; using the bundled MIT KEMAR set", userPath.c_str());
    }
    const char* rel = "assets/hrtf/mit_kemar.sofa";
    if (auto hit = find(rel); !hit.empty()) return hit;
    return rel;
}

std::vector<EndpointInfo> enumEndpoints(IMMDeviceEnumerator* enumerator)
{
    std::vector<EndpointInfo> out;
    if (!enumerator) return out;

    // Determine defaults
    ComPtr<IMMDevice> defRender, defCapture;
    enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &defRender);
    enumerator->GetDefaultAudioEndpoint(eCapture, eConsole, &defCapture);

    wchar_t* defRenderId = nullptr;
    wchar_t* defCaptureId = nullptr;
    if (defRender) defRender->GetId(&defRenderId);
    if (defCapture) defCapture->GetId(&defCaptureId);
    std::string defRenderStr = defRenderId ? wideToUtf8(defRenderId) : "";
    std::string defCaptureStr = defCaptureId ? wideToUtf8(defCaptureId) : "";
    if (defRenderId) CoTaskMemFree(defRenderId);
    if (defCaptureId) CoTaskMemFree(defCaptureId);

    for (int pass = 0; pass < 2; ++pass) {
        EDataFlow flow = (pass == 0) ? eRender : eCapture;
        ComPtr<IMMDeviceCollection> col;
        if (FAILED(enumerator->EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, &col))) continue;
        UINT count = 0;
        col->GetCount(&count);
        for (UINT i = 0; i < count; ++i) {
            ComPtr<IMMDevice> dev;
            if (FAILED(col->Item(i, &dev))) continue;
            wchar_t* id = nullptr;
            dev->GetId(&id);
            std::string idStr = id ? wideToUtf8(id) : "";
            if (id) CoTaskMemFree(id);
            std::string name = friendlyName(dev.Get());
            bool isDefault = (flow == eRender) ? (idStr == defRenderStr) : (idStr == defCaptureStr);
            EndpointInfo info{ idStr, name, flow == eRender, nameContains(name, "AnniAudio"), isDefault };
            endpointDetails(dev.Get(), info);
            out.push_back(std::move(info));
        }
    }
    return out;
}

uint32_t checkedBufferFrames(HRESULT hr, uint32_t frames, uint32_t sampleRate)
{
    if (FAILED(hr) || frames == 0 || frames > 2 * sampleRate) return sampleRate / 100;
    return frames;
}

uint32_t convertBuffer(const float* src, uint32_t srcFrames, uint32_t srcCh, float* dst,
                       uint32_t dstMaxFrames, uint32_t dstCh, double srcToDstRatio, ConvertState& state)
{
    const uint32_t shared = std::min({ srcCh, dstCh, ConvertState::kMaxChannels });
    const auto put = [&](uint32_t frame, auto&& sample) {
        for (uint32_t c = 0; c < dstCh; ++c) dst[frame * dstCh + c] = c < shared ? sample(c) : 0.0f;
    };
    if (srcToDstRatio == 1.0) {
        const uint32_t n = std::min(srcFrames, dstMaxFrames);
        for (uint32_t f = 0; f < n; ++f) put(f, [&](uint32_t c) { return src[f * srcCh + c]; });
        return n;
    }
    // Each output frame lies between two source frames. The last source frame
    // of a packet waits for the first of the next one: position -1 is the frame
    // kept from the packet before. (Until 0.13.14 it was used twice instead,
    // which clicked once per packet.)
    uint32_t n = 0;
    for (; n < dstMaxFrames; ++n) {
        const double floor = std::floor(state.position);
        const auto i = static_cast<int64_t>(floor);
        if (i + 1 >= static_cast<int64_t>(srcFrames)) break;
        const auto frac = static_cast<float>(state.position - floor);
        put(n, [&](uint32_t c) {
            const float s0 = i < 0 ? state.last[c] : src[static_cast<size_t>(i) * srcCh + c];
            const float s1 = src[static_cast<size_t>(i + 1) * srcCh + c];
            return s0 + frac * (s1 - s0);
        });
        state.position += 1.0 / srcToDstRatio;
    }
    if (srcFrames > 0) {
        for (uint32_t c = 0; c < shared; ++c)
            state.last[c] = src[static_cast<size_t>(srcFrames - 1) * srcCh + c];
        state.position = std::max(-1.0, state.position - srcFrames);
    }
    return n;
}

void pcm16ToFloat(const BYTE* src, size_t sampleCount, float* dst)
{
    auto* p = reinterpret_cast<const int16_t*>(src);
    const float scale = 1.0f / 32768.0f;
    for (size_t i = 0; i < sampleCount; ++i) dst[i] = p[i] * scale;
}

static std::string processNameFromId(DWORD pid)
{
    if (pid == 0) return "System Sounds";
    HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!h) return {};
    char path[MAX_PATH] = {};
    DWORD size = MAX_PATH;
    BOOL ok = QueryFullProcessImageNameA(h, 0, path, &size);
    CloseHandle(h);
    if (!ok) return {};
    if (const char* base = strrchr(path, '\\')) return std::string(base + 1);
    if (const char* base = strrchr(path, '/')) return std::string(base + 1);
    return std::string(path);
}

static std::string exeNameFromSessionIdentifier(IAudioSessionControl2* ctrl2)
{
    // Fallback for processes OpenProcess cannot touch (elevated apps, games
    // with anticheat): the session identifier embeds the executable path, e.g.
    // "{guid}|\Device\HarddiskVolume3\...\Spotify.exe%b{guid}".
    wchar_t* sid = nullptr;
    if (FAILED(ctrl2->GetSessionIdentifier(&sid)) || !sid) return {};
    std::string s = wideToUtf8(sid);
    CoTaskMemFree(sid);
    size_t exe = s.find(".exe");
    if (exe == std::string::npos) return {};
    size_t start = s.find_last_of("\\/", exe);
    if (start == std::string::npos) return {};
    return s.substr(start + 1, exe + 4 - (start + 1));
}

static BOOL CALLBACK collectWindowTitle(HWND hwnd, LPARAM lp)
{
    auto* titles = reinterpret_cast<std::unordered_map<DWORD, std::string>*>(lp);
    if (!IsWindowVisible(hwnd)) return TRUE;
    if (GetWindow(hwnd, GW_OWNER) != nullptr) return TRUE; // skip owned popups
    DWORD pid = 0;
    GetWindowThreadProcessId(hwnd, &pid);
    if (!pid || titles->count(pid)) return TRUE; // keep the first (topmost in z-order)
    wchar_t buf[256] = {};
    if (GetWindowTextW(hwnd, buf, 256) <= 0) return TRUE;
    (*titles)[pid] = wideToUtf8(buf);
    return TRUE;
}

int setApplicationLevel(IMMDeviceEnumerator* enumerator, uint32_t pid, std::optional<float> volume,
                        std::optional<bool> muted, std::string* error)
{
    int changed = 0;
    if (!enumerator) return 0;
    ComPtr<IMMDeviceCollection> col;
    if (FAILED(enumerator->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &col))) return 0;
    UINT devCount = 0;
    col->GetCount(&devCount);
    for (UINT d = 0; d < devCount; ++d) {
        ComPtr<IMMDevice> dev;
        if (FAILED(col->Item(d, &dev))) continue;
        ComPtr<IAudioSessionManager2> mgr;
        if (FAILED(dev->Activate(__uuidof(IAudioSessionManager2), CLSCTX_ALL, nullptr,
                                 reinterpret_cast<void**>(mgr.GetAddressOf()))))
            continue;
        ComPtr<IAudioSessionEnumerator> sessions;
        if (FAILED(mgr->GetSessionEnumerator(&sessions))) continue;
        int count = 0;
        sessions->GetCount(&count);
        for (int s = 0; s < count; ++s) {
            ComPtr<IAudioSessionControl> ctrl;
            ComPtr<IAudioSessionControl2> ctrl2;
            DWORD sessionPid = 0;
            if (FAILED(sessions->GetSession(s, &ctrl)) || FAILED(ctrl.As(&ctrl2)) ||
                FAILED(ctrl2->GetProcessId(&sessionPid)) || sessionPid != pid)
                continue;
            ComPtr<ISimpleAudioVolume> vol;
            if (FAILED(ctrl.As(&vol))) continue;
            HRESULT hr = S_OK;
            if (volume) hr = vol->SetMasterVolume(std::clamp(*volume, 0.0f, 1.0f), nullptr);
            if (SUCCEEDED(hr) && muted) hr = vol->SetMute(*muted ? TRUE : FALSE, nullptr);
            if (FAILED(hr)) {
                if (error)
                    *error = "setting the app's volume failed: 0x" + [&] {
                        char buf[12];
                        std::snprintf(buf, sizeof(buf), "%08X", static_cast<unsigned>(hr));
                        return std::string(buf);
                    }();
                continue;
            }
            ++changed;
        }
    }
    return changed;
}

// The best session per process id, and how good it is.
struct FoundSession {
    ApplicationInfo info;
    int score = 0;
};
using FoundSessions = std::unordered_map<DWORD, FoundSession>;

static void collectSessions(IMMDevice& dev, EDataFlow flow, const std::string& endpointName,
                            FoundSessions& found)
{
    ComPtr<IAudioSessionManager2> mgr;
    if (FAILED(dev.Activate(__uuidof(IAudioSessionManager2), CLSCTX_ALL, nullptr,
                            reinterpret_cast<void**>(mgr.GetAddressOf()))))
        return;

    ComPtr<IAudioSessionEnumerator> sessions;
    if (FAILED(mgr->GetSessionEnumerator(&sessions))) return;

    int sessionCount = 0;
    sessions->GetCount(&sessionCount);
    for (int s = 0; s < sessionCount; ++s) {
        ComPtr<IAudioSessionControl> ctrl;
        if (FAILED(sessions->GetSession(s, &ctrl))) continue;

        ComPtr<IAudioSessionControl2> ctrl2;
        if (FAILED(ctrl.As(&ctrl2))) continue;

        DWORD pid = 0;
        if (FAILED(ctrl2->GetProcessId(&pid))) continue;

        // Skip sessions whose process has already exited; they linger
        // in the enumerator until the session manager expires them.
        AudioSessionState sessionState = AudioSessionStateInactive;
        if (SUCCEEDED(ctrl->GetState(&sessionState)) && sessionState == AudioSessionStateExpired) continue;

        // One entry per process id. Apps can hold sessions on several
        // endpoints at once (e.g. before and after being re-routed);
        // report the endpoint of the session that is actually playing,
        // preferring active over inactive, then render over capture.
        bool active = (sessionState == AudioSessionStateActive);
        int score = (active ? 2 : 0) + (flow == eRender ? 1 : 0);
        auto existing = found.find(pid);
        if (existing != found.end() && existing->second.score >= score) continue;

        ComPtr<ISimpleAudioVolume> vol;
        BOOL muted = FALSE;
        float volume = 1.0f;
        if (SUCCEEDED(ctrl.As(&vol))) {
            vol->GetMute(&muted);
            vol->GetMasterVolume(&volume);
        }

        wchar_t* disp = nullptr;
        std::string displayName;
        if (SUCCEEDED(ctrl->GetDisplayName(&disp)) && disp) {
            displayName = wideToUtf8(disp);
            CoTaskMemFree(disp);
        }

        std::string name = processNameFromId(pid);
        if (name.empty()) name = exeNameFromSessionIdentifier(ctrl2.Get());
        if (name.empty()) {
            name = displayName.empty() ? (flow == eRender ? "Unknown app" : "Unknown capture") : displayName;
        }

        ApplicationInfo info;
        info.processId = pid;
        info.name = name;
        info.displayName = displayName;
        info.endpoint = endpointName;
        info.isInput = (flow == eCapture);
        info.isActive = active;
        info.isMuted = (muted != FALSE);
        info.volume = volume;
        info.isSystem = (pid == 0);

        found[pid] = { std::move(info), score };
    }
}

// By name, the system sounds last.
static std::vector<ApplicationInfo> listed(FoundSessions found)
{
    std::vector<ApplicationInfo> out;
    out.reserve(found.size());
    for (auto& kv : found) out.push_back(std::move(kv.second.info));
    std::sort(out.begin(), out.end(), [](const ApplicationInfo& a, const ApplicationInfo& b) {
        if (a.isSystem != b.isSystem) return a.isSystem < b.isSystem;
        return a.name < b.name;
    });
    return out;
}

std::vector<ApplicationInfo> enumSessionsOn(IMMDeviceEnumerator* enumerator, const EndpointInfo& endpoint)
{
    FoundSessions found;
    ComPtr<IMMDevice> dev;
    if (enumerator && SUCCEEDED(enumerator->GetDevice(utf8ToWide(endpoint.id).c_str(), &dev)))
        collectSessions(*dev.Get(), endpoint.isRender ? eRender : eCapture, endpoint.name, found);
    return listed(std::move(found));
}

std::vector<ApplicationInfo> enumAudioSessions(IMMDeviceEnumerator* enumerator,
                                               const std::vector<ProcessEntry>* processes)
{
    if (!enumerator) return {};

    FoundSessions found;
    for (EDataFlow flow : { eRender, eCapture }) {
        ComPtr<IMMDeviceCollection> col;
        if (FAILED(enumerator->EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, &col))) continue;
        UINT devCount = 0;
        col->GetCount(&devCount);
        for (UINT d = 0; d < devCount; ++d) {
            ComPtr<IMMDevice> dev;
            if (SUCCEEDED(col->Item(d, &dev)))
                collectSessions(*dev.Get(), flow, friendlyName(dev.Get()), found);
        }
    }

    // Attach a window title as an identification helper: exe names often have
    // nothing to do with what the user sees on screen. If the audio process is
    // windowless, walk up the parent chain -- but only through processes with
    // the same exe name, so a browser's audio child finds the browser window
    // without ever walking up into explorer.exe.
    std::unordered_map<DWORD, std::string> titles;
    EnumWindows(collectWindowTitle, reinterpret_cast<LPARAM>(&titles));
    // An app the given list does not know has just started: take a new one.
    const auto knows = [&](DWORD pid) {
        return std::any_of(processes->begin(), processes->end(),
                           [pid](const ProcessEntry& p) { return p.pid == pid; });
    };
    std::vector<ProcessEntry> fresh;
    if (!processes || !std::all_of(found.begin(), found.end(),
                                   [&](const auto& kv) { return kv.first == 0 || knows(kv.first); })) {
        fresh = listProcesses();
        processes = &fresh;
    }
    std::unordered_map<DWORD, const ProcessEntry*> parents;
    for (const auto& p : *processes) parents[p.pid] = &p;
    for (auto& kv : found) {
        ApplicationInfo& info = kv.second.info;
        DWORD cur = kv.first;
        for (int hop = 0; hop < 4; ++hop) {
            auto t = titles.find(cur);
            if (t != titles.end()) {
                info.windowTitle = t->second;
                break;
            }
            auto p = parents.find(cur);
            if (p == parents.end()) break;
            auto pp = parents.find(p->second->parentPid);
            if (pp == parents.end()) break;
            if (_stricmp(pp->second->exe.c_str(), info.name.c_str()) != 0) break;
            cur = p->second->parentPid;
        }
    }

    return listed(std::move(found));
}

} // namespace anniaudio::core

namespace {

// Undocumented IPolicyConfig used by Windows to switch default endpoints.
// Method order must match the COM vtable.
struct DeviceShareMode {
    LONG sharedMode;
    UINT32 dummy[2];
};
MIDL_INTERFACE("f8679f50-850a-41cf-9c72-430f290290c8")
IPolicyConfig : public IUnknown
{
public:
    virtual HRESULT STDMETHODCALLTYPE GetMixFormat(LPCWSTR, WAVEFORMATEX**) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetDeviceFormat(LPCWSTR, INT, WAVEFORMATEX**) = 0;
    virtual HRESULT STDMETHODCALLTYPE ResetDeviceFormat(LPCWSTR) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetDeviceFormat(LPCWSTR, WAVEFORMATEX*, WAVEFORMATEX*) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetProcessingPeriod(LPCWSTR, INT, PINT64, PINT64) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetProcessingPeriod(LPCWSTR, PINT64) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetShareMode(LPCWSTR, struct DeviceShareMode*) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetShareMode(LPCWSTR, struct DeviceShareMode*) = 0;
    virtual HRESULT STDMETHODCALLTYPE GetPropertyValue(LPCWSTR, const PROPERTYKEY&, PROPVARIANT*) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetPropertyValue(LPCWSTR, const PROPERTYKEY&, PROPVARIANT) = 0;
    virtual HRESULT STDMETHODCALLTYPE SetDefaultEndpoint(LPCWSTR, ERole) = 0;
};
const CLSID CLSID_PolicyConfigClient = {
    0x870af99c, 0x171d, 0x4f9e, { 0xaf, 0x0d, 0xe6, 0x3d, 0xf4, 0x0c, 0x2b, 0xc9 }
};

} // namespace

namespace anniaudio::core {

namespace {
std::string hex32(HRESULT hr)
{
    char buf[16];
    std::snprintf(buf, sizeof(buf), "0x%08X", static_cast<unsigned>(hr));
    return buf;
}
} // namespace

bool setDefaultEndpoint(const std::string& deviceId, std::string* error)
{
    if (testdevices::enabled()) { // never the real one
        if (testdevices::setDefault(deviceId)) return true;
        if (error) *error = "no such test device";
        return false;
    }
    ComPtr<IPolicyConfig> pc;
    HRESULT hr = CoCreateInstance(CLSID_PolicyConfigClient, nullptr, CLSCTX_ALL, IID_PPV_ARGS(&pc));
    if (FAILED(hr) || !pc) {
        if (error) *error = "cannot create IPolicyConfig: " + hex32(hr);
        return false;
    }
    const std::wstring id = utf8ToWide(deviceId);
    hr = pc->SetDefaultEndpoint(id.c_str(), eConsole);
    if (SUCCEEDED(hr)) hr = pc->SetDefaultEndpoint(id.c_str(), eMultimedia);
    if (SUCCEEDED(hr)) hr = pc->SetDefaultEndpoint(id.c_str(), eCommunications);
    if (FAILED(hr)) {
        if (error) *error = "SetDefaultEndpoint failed: " + hex32(hr);
        return false;
    }
    return true;
}

} // namespace anniaudio::core
