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

#include "default_keeper.hpp"

namespace anniaudio::core {

const char* keeperStateName(KeeperState s)
{
    switch (s) {
    case KeeperState::Off:
        return "off";
    case KeeperState::Waiting:
        return "waiting";
    case KeeperState::Keeping:
        return "keeping";
    case KeeperState::Failed:
        return "failed";
    case KeeperState::GaveUp:
        return "gave-up";
    case KeeperState::NotAllowed:
        return "not-allowed";
    }
    return "off";
}

KeeperAction DefaultKeeper::decide(const KeeperView& v, Clock::time_point now)
{
    if (!v.enabled) {
        off();
        return {};
    }
    if (v.cableId != cableId_ && !v.cableId.empty()) {
        if (!cableId_.empty()) reset(); // another cable: it has to be the default first
        cableId_ = v.cableId;
    }
    if (state_ == KeeperState::Off) state_ = KeeperState::Waiting;
    if (!v.present) {
        if (state_ != KeeperState::GaveUp) state_ = KeeperState::Waiting;
        return {};
    }
    if (v.isDefault) {
        // The cable is the default (again): keep it from now on. After giving
        // up, someone else made it the default: start counting afresh.
        if (state_ == KeeperState::GaveUp) tookBackOnce_ = false;
        armed_ = true;
        state_ = KeeperState::Keeping;
        error_.clear();
        return {};
    }
    if (!armed_ || state_ == KeeperState::GaveUp) return {};
    if (!v.allowed) {
        state_ = KeeperState::NotAllowed;
        return {};
    }
    if (tookBackOnce_ && now - lastTakeBack_ < kFightWindow) {
        state_ = KeeperState::GaveUp;
        movedTo_ = v.currentDefault;
        return {};
    }
    return { true, v.cableId, v.currentDefault };
}

bool DefaultKeeper::tookBack(bool ok, const std::string& from, const std::string& why, Clock::time_point now)
{
    if (ok) {
        ++count_;
        from_ = from;
        error_.clear();
        tookBackOnce_ = true;
        lastTakeBack_ = now;
        state_ = KeeperState::Keeping;
        return false;
    }
    const bool fresh = why != error_;
    error_ = why;
    state_ = KeeperState::Failed;
    return fresh;
}

void DefaultKeeper::reset()
{
    state_ = KeeperState::Waiting;
    armed_ = false;
    tookBackOnce_ = false;
    error_.clear();
    movedTo_.clear();
}

void DefaultKeeper::off()
{
    reset();
    state_ = KeeperState::Off;
}

void DefaultKeeper::arm()
{
    reset();
    armed_ = true;
}

std::string DefaultKeeper::problem(const std::string& cable) const
{
    if (state_ == KeeperState::GaveUp)
        return "the Windows default output keeps moving away from '" + cable + "' (now '" + movedTo_ +
               "'); not taking it back again until it is the default again";
    if (state_ == KeeperState::Failed)
        return "cannot make '" + cable + "' the Windows default output again: " + error_;
    return {};
}

} // namespace anniaudio::core
