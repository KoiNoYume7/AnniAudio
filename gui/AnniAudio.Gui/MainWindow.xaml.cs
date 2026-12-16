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

using System.ComponentModel;
using System.Runtime.InteropServices;
using AnniAudio.Gui.ViewModels;
using Microsoft.UI;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Windows.Graphics;
using Windows.UI;

namespace AnniAudio.Gui;

public sealed partial class MainWindow : Window
{
    private const int WidthDip = 640;
    private const int HeightDip = 820;

    private readonly Options _options;

    public MainWindow(Options options)
    {
        _options = options;
        var accent = Application.Current.Resources.TryGetValue("SystemAccentColor", out var a) && a is Color c
            ? c
            : Color.FromArgb(0xff, 0x00, 0x67, 0xc0);
        ViewModel = new MainViewModel(DispatcherQueue, options, accent);
        InitializeComponent();

        if (options.Theme is "light" or "dark")
            Root.RequestedTheme = options.Theme == "light" ? ElementTheme.Light : ElementTheme.Dark;

        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.TitleBar.PreferredHeightOption = Microsoft.UI.Windowing.TitleBarHeightOption.Tall;
        if (options.Screenshot is null)
            SystemBackdrop = new MicaBackdrop();
        else
            PlainBackground.Visibility = Visibility.Visible;

        // A screenshot is tall enough for everything to show.
        var scale = GetDpiForWindow(WinRT.Interop.WindowNative.GetWindowHandle(this)) / 96.0;
        var height = options.Screenshot is null ? HeightDip : 1160;
        AppWindow.Resize(new SizeInt32((int)(WidthDip * scale), (int)(height * scale)));

        ViewModel.PropertyChanged += OnViewModelChanged;
        UpdateStatusDot();
        Root.Loaded += OnLoaded;
        Closed += async (_, _) => await ViewModel.DisposeAsync();
    }

    public MainViewModel ViewModel { get; }

    // Screenshots (tests) open off-screen and never take the focus.
    public void Show()
    {
        if (_options.Screenshot is null)
        {
            Activate();
            return;
        }
        AppWindow.Move(new PointInt32(-30000, -30000));
        AppWindow.Show(activateWindow: false);
    }

    private async void OnLoaded(object sender, RoutedEventArgs e)
    {
        Root.Loaded -= OnLoaded;
        if (_options.Screenshot is { } path)
        {
            // A Window's x:Bind starts on activation, which a screenshot never gets.
            Bindings.Update();
            var shown = new TaskCompletionSource();
            ViewModel.FirstState += () => shown.TrySetResult();
            _ = ViewModel.StartAsync();
            await Task.WhenAny(shown.Task, Task.Delay(TimeSpan.FromSeconds(6)));
            await Screenshot.SaveAsync(this, Root, path);
            Close();
            return;
        }
        await ViewModel.StartAsync();
    }

    private void OnViewModelChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName == nameof(MainViewModel.Connection)) UpdateStatusDot();
    }

    private void UpdateStatusDot()
    {
        StatusDot.Fill = new SolidColorBrush(ViewModel.Connection switch
        {
            Connection.Connected => Color.FromArgb(0xff, 0x2e, 0xb8, 0x5c),
            Connection.Offline => Color.FromArgb(0xff, 0xe8, 0x5d, 0x4a),
            _ => Color.FromArgb(0xff, 0xe0, 0xa8, 0x2e),
        });
    }

    private async void OnSceneClick(object sender, RoutedEventArgs e)
    {
        if (sender is Button { Tag: string name }) await ViewModel.ApplySceneAsync(name);
    }

    private void OnMessageClosed(InfoBar sender, object args) => ViewModel.Message = "";

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hwnd);
}
