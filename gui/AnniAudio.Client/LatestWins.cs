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

namespace AnniAudio.Client;

// Coalesces rapid writes (a fader being dragged) per key: at most one request
// in flight per key, and only the newest value is sent next. Failures go to
// Failed; nothing is retried.
public sealed class LatestWins
{
    private readonly object _lock = new();
    private readonly Dictionary<string, Func<Task>> _pending = [];
    private readonly HashSet<string> _running = [];

    public event Action<Exception>? Failed;

    public void Submit(string key, Func<Task> send)
    {
        lock (_lock)
        {
            _pending[key] = send;
            if (!_running.Add(key)) return; // the running loop picks it up
        }
        _ = Task.Run(() => DrainAsync(key));
    }

    private async Task DrainAsync(string key)
    {
        while (true)
        {
            Func<Task> next;
            lock (_lock)
            {
                if (!_pending.Remove(key, out next!))
                {
                    _running.Remove(key);
                    return;
                }
            }
            try
            {
                await next();
            }
            catch (Exception e)
            {
                Failed?.Invoke(e);
            }
        }
    }
}
