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

#include "output_follow.hpp"

#include "default_fallback.hpp"

#include <algorithm>
#include <cctype>

namespace anniaudio::core {
namespace {

constexpr int kFormFactorDisplay = 9; // DigitalAudioDisplayDevice

std::string upper(std::string s)
{
    for (auto& c : s) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));
    return s;
}

bool isDisplay(const FollowDevice& d)
{
    return d.formFactor == kFormFactorDisplay;
}

} // namespace

bool canFollow(const FollowDevice& d)
{
    const std::string e = upper(d.enumerator);
    if (e == "ROOT" || e == "BTHHFENUM") return false; // virtual drivers; Bluetooth hands-free (call quality)
    if (d.name == kAutoOutputName || looksLikeVirtualCable(d.name)) return false;
    return d.name.find("Hands-Free") == std::string::npos;
}

void FollowOrder::load(std::vector<std::string> order)
{
    order_.clear();
    for (auto& n : order)
        if (!n.empty() && std::find(order_.begin(), order_.end(), n) == order_.end()) order_.push_back(n);
    primed_ = false;
    lastSeen_.clear();
}

bool FollowOrder::update(const std::vector<FollowDevice>& present, const std::string& windowsDefault)
{
    const auto before = order_;
    std::vector<const FollowDevice*> usable;
    for (const auto& d : present)
        if (canFollow(d)) usable.push_back(&d);

    auto known = [&](const std::string& n) {
        return std::find(order_.begin(), order_.end(), n) != order_.end();
    };
    auto toFront = [&](const std::string& n) {
        order_.erase(std::remove(order_.begin(), order_.end(), n), order_.end());
        order_.insert(order_.begin(), n);
    };

    if (!primed_) {
        // Start: nothing "connected just now". An empty order starts with the
        // Windows default, then the rest, displays last.
        if (order_.empty()) {
            for (const auto* d : usable)
                if (d->name == windowsDefault) order_.push_back(d->name);
        }
        for (int displays = 0; displays < 2; ++displays)
            for (const auto* d : usable)
                if (isDisplay(*d) == (displays == 1) && !known(d->name)) order_.push_back(d->name);
    } else {
        for (const auto* d : usable) {
            if (lastSeen_.count(d->name)) continue;
            if (isDisplay(*d)) {
                if (!known(d->name)) order_.push_back(d->name);
            } else {
                toFront(d->name);
            }
        }
    }
    primed_ = true;
    lastSeen_.clear();
    for (const auto* d : usable) lastSeen_.insert(d->name);
    return order_ != before;
}

bool FollowOrder::promote(const std::string& name, const std::vector<FollowDevice>& present)
{
    for (const auto& d : present) {
        if (d.name != name || !canFollow(d)) continue;
        order_.erase(std::remove(order_.begin(), order_.end(), name), order_.end());
        order_.insert(order_.begin(), name);
        return true;
    }
    return false;
}

std::string FollowOrder::pick(const std::vector<FollowDevice>& present) const
{
    for (const auto& n : order_)
        for (const auto& d : present)
            if (d.name == n && canFollow(d)) return n;
    return {};
}

} // namespace anniaudio::core
