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

namespace AnniAudio.Gui.Shell;

// The notification-area icon, straight on the Win32 API (Shell_NotifyIcon)
// through a subclass of the main window, so no extra package is needed.
// Left click: Activated. Right click: a menu built by BuildMenu; the chosen
// item's action runs on the UI thread.
public sealed partial class TrayIcon : IDisposable
{
    private const uint CallbackMessage = 0x8000 + 0x41; // WM_APP + 0x41
    private const uint IconId = 1;

    private readonly IntPtr _hwnd;
    private readonly IntPtr _icon;
    private readonly uint _taskbarCreated;
    private readonly SubclassProc _proc; // kept alive: Windows calls it
    private string _tip;
    private bool _added;

    public TrayIcon(IntPtr hwnd, string iconPath, string tip)
    {
        _hwnd = hwnd;
        _tip = tip;
        var size = GetSystemMetrics(49); // SM_CXSMICON
        _icon = LoadImage(IntPtr.Zero, iconPath, 1 /* IMAGE_ICON */, size, size, 0x10 /* LR_LOADFROMFILE */);
        _taskbarCreated = RegisterWindowMessage("TaskbarCreated");
        _proc = WndProc;
        SetWindowSubclass(_hwnd, _proc, 0x414E4E49, IntPtr.Zero);
        Add();
    }

    public event Action? Activated;

    // Items for the right-click menu, asked for each time it opens.
    public Func<IReadOnlyList<MenuItem>>? BuildMenu { get; set; }

    public string Tip
    {
        get => _tip;
        set
        {
            if (_tip == value) return;
            _tip = value;
            var data = Data(0x4 /* NIF_TIP */);
            Shell_NotifyIcon(1 /* NIM_MODIFY */, ref data);
        }
    }

    // A one-line notification from the icon (Windows shows it as a toast).
    public void Notify(string title, string text)
    {
        var data = Data(0x10 /* NIF_INFO */);
        data.szInfoTitle = title;
        data.szInfo = text;
        data.dwInfoFlags = 0x4 | 0x20; // NIIF_USER | NIIF_LARGE_ICON: our icon
        data.hBalloonIcon = _icon;
        Shell_NotifyIcon(1, ref data);
    }

    public void Dispose()
    {
        if (_added)
        {
            var data = Data(0);
            Shell_NotifyIcon(2 /* NIM_DELETE */, ref data);
            _added = false;
        }
        RemoveWindowSubclass(_hwnd, _proc, 0x414E4E49);
        if (_icon != IntPtr.Zero) DestroyIcon(_icon);
    }

    private void Add()
    {
        var data = Data(0x1 | 0x2 | 0x4 /* NIF_MESSAGE | NIF_ICON | NIF_TIP */);
        _added = Shell_NotifyIcon(0 /* NIM_ADD */, ref data);
        data.uVersionOrTimeout = 4; // NOTIFYICON_VERSION_4
        Shell_NotifyIcon(4 /* NIM_SETVERSION */, ref data);
    }

    private NotifyIconData Data(uint flags) => new()
    {
        cbSize = (uint)Marshal.SizeOf<NotifyIconData>(),
        hWnd = _hwnd,
        uID = IconId,
        uFlags = flags,
        uCallbackMessage = CallbackMessage,
        hIcon = _icon,
        szTip = _tip.Length > 127 ? _tip[..127] : _tip,
        szInfo = "",
        szInfoTitle = "",
    };

    private IntPtr WndProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam, UIntPtr id, IntPtr data)
    {
        if (msg == CallbackMessage)
        {
            switch ((uint)(lParam.ToInt64() & 0xFFFF))
            {
                case 0x0400: // NIN_SELECT (left click)
                case 0x0401: // NIN_KEYSELECT
                    Activated?.Invoke();
                    break;
                case 0x007B: // WM_CONTEXTMENU (right click)
                    ShowMenu();
                    break;
            }
            return IntPtr.Zero;
        }
        if (msg == _taskbarCreated) Add(); // Explorer restarted: the icon is gone
        return DefSubclassProc(hwnd, msg, wParam, lParam);
    }

    private void ShowMenu()
    {
        var items = BuildMenu?.Invoke() ?? [];
        var menu = CreatePopupMenu();
        var actions = new Dictionary<uint, Action>();
        var nextId = 1u;
        void Fill(IntPtr target, IReadOnlyList<MenuItem> list)
        {
            foreach (var item in list)
            {
                if (item.Separator)
                {
                    AppendMenu(target, 0x800 /* MF_SEPARATOR */, UIntPtr.Zero, null);
                }
                else if (item.Children is { Count: > 0 } children)
                {
                    var sub = CreatePopupMenu();
                    Fill(sub, children);
                    AppendMenu(target, 0x10 /* MF_POPUP */, (UIntPtr)(ulong)sub, item.Text);
                }
                else
                {
                    var flags = (item.Enabled ? 0u : 0x1u /* MF_GRAYED */) | (item.Checked ? 0x8u : 0u);
                    AppendMenu(target, flags, (UIntPtr)nextId, item.Text);
                    if (item.Action is { } a) actions[nextId] = a;
                    nextId++;
                }
            }
        }
        Fill(menu, items);
        if (items.FirstOrDefault(i => i.Default) is not null) SetMenuDefaultItem(menu, 0, 1);
        GetCursorPos(out var pt);
        SetForegroundWindow(_hwnd); // or the menu won't close on a click elsewhere
        var chosen = TrackPopupMenuEx(menu, 0x100 /* TPM_RETURNCMD */ | 0x20 /* TPM_BOTTOMALIGN */,
            pt.X, pt.Y, _hwnd, IntPtr.Zero);
        DestroyMenu(menu);
        if (chosen != 0 && actions.TryGetValue((uint)chosen, out var action)) action();
    }

    public sealed record MenuItem(string Text, Action? Action = null)
    {
        public bool Enabled { get; init; } = true;
        public bool Checked { get; init; }
        public bool Default { get; init; }
        public bool Separator { get; init; }
        public IReadOnlyList<MenuItem>? Children { get; init; }

        public static MenuItem Line { get; } = new("") { Separator = true };
    }

    private delegate IntPtr SubclassProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam, UIntPtr id, IntPtr data);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct NotifyIconData
    {
        public uint cbSize;
        public IntPtr hWnd;
        public uint uID;
        public uint uFlags;
        public uint uCallbackMessage;
        public IntPtr hIcon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szTip;
        public uint dwState;
        public uint dwStateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string szInfo;
        public uint uVersionOrTimeout;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string szInfoTitle;
        public uint dwInfoFlags;
        public Guid guidItem;
        public IntPtr hBalloonIcon;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Point
    {
        public int X;
        public int Y;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    private static extern bool Shell_NotifyIcon(uint message, ref NotifyIconData data);

    [DllImport("comctl32.dll")]
    private static extern bool SetWindowSubclass(IntPtr hwnd, SubclassProc proc, uint id, IntPtr data);

    [DllImport("comctl32.dll")]
    private static extern bool RemoveWindowSubclass(IntPtr hwnd, SubclassProc proc, uint id);

    [DllImport("comctl32.dll")]
    private static extern IntPtr DefSubclassProc(IntPtr hwnd, uint msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern uint RegisterWindowMessage(string name);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr LoadImage(IntPtr hinst, string name, uint type, int cx, int cy, uint flags);

    [DllImport("user32.dll")]
    private static extern bool DestroyIcon(IntPtr icon);

    [DllImport("user32.dll")]
    private static extern int GetSystemMetrics(int index);

    [DllImport("user32.dll")]
    private static extern IntPtr CreatePopupMenu();

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool AppendMenu(IntPtr menu, uint flags, UIntPtr id, string? text);

    [DllImport("user32.dll")]
    private static extern bool SetMenuDefaultItem(IntPtr menu, uint item, uint byPosition);

    [DllImport("user32.dll")]
    private static extern bool DestroyMenu(IntPtr menu);

    [DllImport("user32.dll")]
    private static extern int TrackPopupMenuEx(IntPtr menu, uint flags, int x, int y, IntPtr hwnd, IntPtr tpm);

    [DllImport("user32.dll")]
    private static extern bool GetCursorPos(out Point point);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hwnd);
}
