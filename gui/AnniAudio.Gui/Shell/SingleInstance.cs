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

namespace AnniAudio.Gui.Shell;

// One GUI per mixer port. A second start asks the first to show its window
// (or to quit, with --quit) and exits; a second --background start just exits.
public sealed class SingleInstance : IDisposable
{
    private readonly Mutex _mutex;
    private readonly EventWaitHandle _show;
    private readonly EventWaitHandle _quit;
    private readonly RegisteredWaitHandle _showWait;
    private readonly RegisteredWaitHandle _quitWait;

    private SingleInstance(Mutex mutex, EventWaitHandle show, EventWaitHandle quit, Action onShow, Action onQuit)
    {
        _mutex = mutex;
        _show = show;
        _quit = quit;
        _showWait = ThreadPool.RegisterWaitForSingleObject(show, (_, _) => onShow(), null, Timeout.Infinite, false);
        _quitWait = ThreadPool.RegisterWaitForSingleObject(quit, (_, _) => onQuit(), null, Timeout.Infinite, true);
    }

    public enum Request
    {
        None,
        Show,
        Quit,
    }

    // The first instance: a guard to keep. Another one runs already: null,
    // after passing it the request.
    public static SingleInstance? Claim(int port, Request request, Action onShow, Action onQuit)
    {
        var mutex = new Mutex(true, $"Local\\AnniAudioGui-{port}", out var first);
        var show = new EventWaitHandle(false, EventResetMode.AutoReset, $"Local\\AnniAudioGui-Show-{port}");
        var quit = new EventWaitHandle(false, EventResetMode.AutoReset, $"Local\\AnniAudioGui-Quit-{port}");
        if (first && request != Request.Quit) return new SingleInstance(mutex, show, quit, onShow, onQuit);
        if (!first && request == Request.Show) show.Set();
        if (!first && request == Request.Quit) quit.Set();
        show.Dispose();
        quit.Dispose();
        if (first) mutex.ReleaseMutex();
        mutex.Dispose();
        return null;
    }

    public void Dispose()
    {
        _showWait.Unregister(null);
        _quitWait.Unregister(null);
        _show.Dispose();
        _quit.Dispose();
        _mutex.ReleaseMutex();
        _mutex.Dispose();
    }
}
