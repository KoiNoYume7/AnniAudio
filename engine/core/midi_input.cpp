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

#include "midi_input.hpp"
#include "log.hpp"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include <windows.h>
#include <mmsystem.h>

namespace anniaudio::midi {

class MidiInput::Impl {
public:
    HMIDIIN handle = nullptr;
    Callback callback;

    static void CALLBACK midiInProc(HMIDIIN hMidiIn, UINT wMsg,
                                    DWORD_PTR dwInstance,
                                    DWORD_PTR dwParam1, DWORD_PTR dwParam2)
    {
        (void)hMidiIn;
        (void)dwParam2;
        auto* self = reinterpret_cast<Impl*>(dwInstance);
        if (!self || !self->callback) return;

        if (wMsg == MIM_DATA) {
            MidiMessage msg;
            msg.status = static_cast<uint8_t>(dwParam1 & 0xFF);
            msg.data1  = static_cast<uint8_t>((dwParam1 >> 8) & 0xFF);
            msg.data2  = static_cast<uint8_t>((dwParam1 >> 16) & 0xFF);
            self->callback(msg);
        }
    }
};

namespace {

static bool nameContains(const std::string& hay, const std::string& needle)
{
    if (needle.empty()) return true;
    auto it = std::search(hay.begin(), hay.end(), needle.begin(), needle.end(),
        [](char a, char b){ return std::tolower(static_cast<unsigned char>(a)) == std::tolower(static_cast<unsigned char>(b)); });
    return it != hay.end();
}

static std::string wideToUtf8(const wchar_t* w)
{
    if (!w) return {};
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 0) return {};
    std::string s(n - 1, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w, -1, s.data(), n, nullptr, nullptr);
    return s;
}

} // anonymous namespace

MidiInput::MidiInput() : m_impl(std::make_unique<Impl>()) {}
MidiInput::~MidiInput() { close(); }

std::vector<std::string> MidiInput::listDevices()
{
    std::vector<std::string> out;
    UINT n = midiInGetNumDevs();
    for (UINT i = 0; i < n; ++i) {
        MIDIINCAPSW caps;
        if (midiInGetDevCapsW(i, &caps, sizeof(caps)) == MMSYSERR_NOERROR) {
            out.push_back(wideToUtf8(caps.szPname));
        }
    }
    return out;
}

bool MidiInput::open(const std::string& nameHint, Callback cb)
{
    close();
    m_impl->callback = std::move(cb);

    UINT n = midiInGetNumDevs();
    int deviceId = -1;
    for (UINT i = 0; i < n; ++i) {
        MIDIINCAPSW caps;
        if (midiInGetDevCapsW(i, &caps, sizeof(caps)) == MMSYSERR_NOERROR) {
            std::string name = wideToUtf8(caps.szPname);
            ANNI_LOGI("midi", "Found input: %s", name.c_str());
            if (deviceId < 0 && nameContains(name, nameHint)) {
                deviceId = static_cast<int>(i);
            }
        }
    }

    if (deviceId < 0) {
        ANNI_LOGE("midi", "No MIDI input device matched '%s'", nameHint.c_str());
        return false;
    }

    MMRESULT r = midiInOpen(&m_impl->handle, static_cast<UINT>(deviceId),
                            reinterpret_cast<DWORD_PTR>(&Impl::midiInProc),
                            reinterpret_cast<DWORD_PTR>(m_impl.get()),
                            CALLBACK_FUNCTION);
    if (r != MMSYSERR_NOERROR) {
        ANNI_LOGE("midi", "midiInOpen failed: %u", static_cast<unsigned>(r));
        return false;
    }

    r = midiInStart(m_impl->handle);
    if (r != MMSYSERR_NOERROR) {
        ANNI_LOGE("midi", "midiInStart failed: %u", static_cast<unsigned>(r));
        midiInClose(m_impl->handle);
        m_impl->handle = nullptr;
        return false;
    }

    ANNI_LOGI("midi", "Opened device %d", deviceId);
    return true;
}

void MidiInput::close()
{
    if (m_impl->handle) {
        midiInStop(m_impl->handle);
        midiInClose(m_impl->handle);
        m_impl->handle = nullptr;
    }
    m_impl->callback = nullptr;
}

bool MidiInput::isOpen() const noexcept
{
    return m_impl->handle != nullptr;
}

} // namespace anniaudio::midi
