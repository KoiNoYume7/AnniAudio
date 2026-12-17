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
using AnniAudio.Gui.ViewModels;
using Microsoft.UI;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using Windows.Graphics;
using Windows.UI;

namespace AnniAudio.Gui;

// The volume keys' on-screen feedback, like Windows' own volume flyout.
public sealed partial class OverlayWindow : Window
{
    private const int WidthDip = 340;
    private const int HeightDip = 86;
    private static readonly TimeSpan ShowFor = TimeSpan.FromSeconds(1.6);

    private readonly IntPtr _hwnd;
    private readonly DispatcherQueueTimer _hide;
    private readonly Color _accent;

    public OverlayWindow(Color accent, bool forScreenshot = false)
    {
        _accent = accent;
        InitializeComponent();
        _hwnd = WinRT.Interop.WindowNative.GetWindowHandle(this);

        var presenter = OverlappedPresenter.Create();
        presenter.SetBorderAndTitleBar(true, false);
        presenter.IsResizable = false;
        presenter.IsMaximizable = false;
        presenter.IsMinimizable = false;
        presenter.IsAlwaysOnTop = true;
        AppWindow.SetPresenter(presenter);
        AppWindow.IsShownInSwitchers = false;
        if (forScreenshot)
            PlainBackground.Visibility = Visibility.Visible;
        else
            SystemBackdrop = new DesktopAcrylicBackdrop();

        // Never focused, clicks go through, not in Alt+Tab or the taskbar.
        var ex = GetWindowLongPtr(_hwnd, -20 /* GWL_EXSTYLE */);
        ex |= 0x08000000 /* WS_EX_NOACTIVATE */ | 0x00000020 /* WS_EX_TRANSPARENT */ | 0x00000080 /* WS_EX_TOOLWINDOW */;
        SetWindowLongPtr(_hwnd, -20, ex);
        var round = 2; // DWMWCP_ROUND
        DwmSetWindowAttribute(_hwnd, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, ref round, sizeof(int));

        _hide = DispatcherQueue.CreateTimer();
        _hide.Interval = ShowFor;
        _hide.IsRepeating = false;
        _hide.Tick += (_, _) => AppWindow.Hide();
    }

    public UIElement Surface => Root;

    // Shows what the keys did; each press keeps it up a little longer.
    public void Show(KeyFeedback f, bool offScreen = false)
    {
        Render(f);
        var scale = GetDpiForWindow(_hwnd) / 96.0;
        var size = new SizeInt32((int)(WidthDip * scale), (int)(HeightDip * scale));
        AppWindow.Resize(size);
        if (offScreen)
        {
            AppWindow.Move(new PointInt32(-30000, -30000));
        }
        else
        {
            // Bottom centre, above the taskbar, on the screen with the mouse.
            GetCursorPos(out var cursor);
            var area = DisplayArea.GetFromPoint(new PointInt32(cursor.X, cursor.Y), DisplayAreaFallback.Primary).WorkArea;
            AppWindow.Move(new PointInt32(area.X + (area.Width - size.Width) / 2,
                area.Y + area.Height - size.Height - (int)(24 * scale)));
        }
        AppWindow.Show(activateWindow: false);
        if (offScreen) return;
        _hide.Stop();
        _hide.Start();
    }

    private void Render(KeyFeedback f)
    {
        var color = f.IsWindows ? _accent : ChannelViewModel.ParseColor(f.Color, _accent);
        IconBox.Background = new SolidColorBrush(Color.FromArgb(0x2e, color.R, color.G, color.B));
        Icon.Foreground = new SolidColorBrush(color);
        Fill.Fill = new SolidColorBrush(color);
        Caption.Text = f.Switched ? Text.Get("OverlaySwitched") : Text.Get("OverlayVolume");
        if (f.IsWindows)
        {
            Icon.Glyph = "";
            Heading.Text = Text.Get("OverlayWindows");
            Bar.Visibility = Visibility.Collapsed;
            Percent.Text = "";
            return;
        }
        Icon.Glyph = f.Muted ? "" : GroupViewModel.GlyphFor(f.Title);
        Heading.Text = f.Title;
        Bar.Visibility = Visibility.Visible;
        Bar.Opacity = f.Muted ? 0.45 : 1;
        FillScale.ScaleX = Math.Clamp(f.Volume / 100.0, 0, 1);
        Percent.Text = f.Muted ? Text.Get("OverlayMuted") : $"{f.Volume:0}%";
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Point
    {
        public int X;
        public int Y;
    }

    [DllImport("user32.dll")]
    private static extern bool GetCursorPos(out Point point);

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hwnd);

    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")]
    private static extern long GetWindowLongPtr(IntPtr hwnd, int index);

    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW")]
    private static extern long SetWindowLongPtr(IntPtr hwnd, int index, long value);

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);
}
