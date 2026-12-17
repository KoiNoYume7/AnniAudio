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

using System.Runtime.InteropServices;
using AnniAudio.Client;

namespace AnniAudio.Gui.Shell;

// Catches the keyboard's volume keys system-wide (a low-level keyboard hook)
// on its own thread, so a busy window can never delay a key. OnKey decides at
// once: true takes the key (Windows doesn't see it), false leaves it to Windows.
public sealed class KeyboardHook : IDisposable
{
    private const int WhKeyboardLl = 13;
    private const uint VkVolumeMute = 0xAD;
    private const uint VkVolumeDown = 0xAE;
    private const uint VkVolumeUp = 0xAF;
    private const int VkControl = 0x11;

    private readonly Func<KeyPress, bool> _onKey;
    private readonly Thread _thread;
    private readonly HookProc _proc; // kept alive: Windows calls it
    private readonly HashSet<uint> _taken = []; // keys whose key-up we swallow too
    private uint _threadId;

    public KeyboardHook(Func<KeyPress, bool> onKey)
    {
        _onKey = onKey;
        _proc = Callback;
        var ready = new ManualResetEventSlim();
        _thread = new Thread(() =>
        {
            _threadId = GetCurrentThreadId();
            var hook = SetWindowsHookEx(WhKeyboardLl, _proc, GetModuleHandle(null), 0);
            Installed = hook != IntPtr.Zero;
            ready.Set();
            while (GetMessage(out var msg, IntPtr.Zero, 0, 0) > 0)
            {
                TranslateMessage(ref msg);
                DispatchMessage(ref msg);
            }
            if (hook != IntPtr.Zero) UnhookWindowsHookEx(hook);
        })
        { IsBackground = true, Name = "AnniAudio volume keys" };
        _thread.Start();
        ready.Wait(TimeSpan.FromSeconds(5));
    }

    public bool Installed { get; private set; }

    public void Dispose()
    {
        if (_threadId != 0) PostThreadMessage(_threadId, 0x0012 /* WM_QUIT */, IntPtr.Zero, IntPtr.Zero);
        _thread.Join(TimeSpan.FromSeconds(2));
    }

    private IntPtr Callback(int code, IntPtr wParam, IntPtr lParam)
    {
        if (code >= 0)
        {
            var info = Marshal.PtrToStructure<KbdLlHookStruct>(lParam);
            VolumeKey? key = info.vkCode switch
            {
                VkVolumeUp => VolumeKey.Up,
                VkVolumeDown => VolumeKey.Down,
                VkVolumeMute => VolumeKey.Mute,
                _ => null,
            };
            // Keys sent by software count too (vendor tools such as Logi Options
            // send volume keys that way); AnniAudio itself never sends any.
            if (key is { } k)
            {
                var msg = wParam.ToInt32();
                var down = msg is 0x0100 or 0x0104; // WM_KEYDOWN, WM_SYSKEYDOWN
                if (down)
                {
                    var ctrl = (GetAsyncKeyState(VkControl) & 0x8000) != 0;
                    bool take;
                    try
                    {
                        take = _onKey(new KeyPress(k, ctrl));
                    }
                    catch
                    {
                        take = false; // never lose a key to a bug: Windows gets it
                    }
                    if (take)
                    {
                        _taken.Add(info.vkCode);
                        return 1;
                    }
                    _taken.Remove(info.vkCode);
                }
                else if (_taken.Remove(info.vkCode))
                {
                    return 1;
                }
            }
        }
        return CallNextHookEx(IntPtr.Zero, code, wParam, lParam);
    }

    private delegate IntPtr HookProc(int code, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)]
    private struct KbdLlHookStruct
    {
        public uint vkCode;
        public uint scanCode;
        public uint flags;
        public uint time;
        public UIntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Msg
    {
        public IntPtr hwnd;
        public uint message;
        public IntPtr wParam;
        public IntPtr lParam;
        public uint time;
        public int x;
        public int y;
    }

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr SetWindowsHookEx(int id, HookProc proc, IntPtr module, uint threadId);

    [DllImport("user32.dll")]
    private static extern bool UnhookWindowsHookEx(IntPtr hook);

    [DllImport("user32.dll")]
    private static extern IntPtr CallNextHookEx(IntPtr hook, int code, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int key);

    [DllImport("user32.dll")]
    private static extern int GetMessage(out Msg msg, IntPtr hwnd, uint min, uint max);

    [DllImport("user32.dll")]
    private static extern bool TranslateMessage(ref Msg msg);

    [DllImport("user32.dll")]
    private static extern IntPtr DispatchMessage(ref Msg msg);

    [DllImport("user32.dll")]
    private static extern bool PostThreadMessage(uint thread, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr GetModuleHandle(string? name);
}
