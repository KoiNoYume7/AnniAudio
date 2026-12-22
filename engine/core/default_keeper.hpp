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

// Keeps the one cable the Windows default output in single-cable mode
// (0.13.8). When the default moves away from the cable (a device plugged in,
// a driver, another program), apps play past the mixer; the engine sets the
// cable as default again and says so. Only a default that moved away is taken
// back: the cable must have been the default first, so a user who declined
// making it the default is left alone. A config loaded at startup with the
// setting on counts as agreed (arm()): after a restart or a reboot the
// default may already have moved, and it is taken back too (0.13.9; until
// then the keeper waited for a default it never saw). If it moves away again within
// kFightWindow of a take-back, the keeper stops and only reports, so it never
// fights the user or another program; it keeps again once the cable is the
// default again (set by someone else) or the setting changes.
//
// Pure logic, no COM: the matrix feeds it every maintenance pass and makes
// the change itself, so it is tested without touching the user's defaults.

#pragma once

#include <chrono>
#include <cstdint>
#include <string>

namespace anniaudio::core {

// The situation in one maintenance pass.
struct KeeperView {
    bool enabled = false;   // single-cable mode on and keepDefault set
    bool allowed = true;    // this engine may change Windows defaults (not --no-default-changes)
    bool present = false;   // the cable is connected
    bool isDefault = false; // the cable is the default output now
    std::string cableId;
    std::string currentDefault; // the default output's name now
};

enum class KeeperState {
    Off,        // mode or setting off
    Waiting,    // the cable has not been the default yet, or is not connected
    Keeping,    // the cable is the default; watching
    Failed,     // taking it back failed; trying again every pass
    GaveUp,     // it moved away again right after a take-back; only reporting
    NotAllowed, // it would take it back, but this engine may not change defaults
};

const char* keeperStateName(KeeperState s);

struct KeeperAction {
    bool takeBack = false;
    std::string cableId;
    std::string from; // the default it replaces
};

class DefaultKeeper {
public:
    using Clock = std::chrono::steady_clock;
    static constexpr std::chrono::seconds kFightWindow{ 30 };

    // What to do in this pass.
    KeeperAction decide(const KeeperView& v, Clock::time_point now);
    // The result of a take-back decide() asked for. Returns true when this
    // failure has a new reason (log it once).
    bool tookBack(bool ok, const std::string& from, const std::string& why, Clock::time_point now);
    // The setting or the cable changed: start over (Waiting).
    void reset();
    // One-cable mode, or keeping the default, is switched off.
    void off();
    // The config loaded at startup asks for it: keep the cable the default
    // without seeing it as the default first.
    void arm();

    KeeperState state() const { return state_; }
    uint32_t count() const { return count_; }             // take-backs so far
    const std::string& lastFrom() const { return from_; } // the default last replaced
    const std::string& error() const { return error_; }   // why the last take-back failed
    // A sentence for /api/health problems when the keeper cannot do its job
    // (Failed, GaveUp); empty otherwise.
    std::string problem(const std::string& cable) const;

private:
    KeeperState state_ = KeeperState::Off;
    bool armed_ = false; // the cable has been the default since the last reset
    bool tookBackOnce_ = false;
    Clock::time_point lastTakeBack_{};
    uint32_t count_ = 0;
    std::string cableId_, from_, error_, movedTo_;
};

} // namespace anniaudio::core
