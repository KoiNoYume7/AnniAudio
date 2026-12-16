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
using System.Diagnostics;
using System.Runtime.InteropServices;
using AnniAudio.Client;
using AnniAudio.Gui.Shell;
using AnniAudio.Gui.ViewModels;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Windows.ApplicationModel.DataTransfer;
using Windows.Graphics;
using Windows.UI;

namespace AnniAudio.Gui;

public sealed partial class MainWindow : Window
{
    private const int WidthDip = 640;
    private const int HeightDip = 820;

    private readonly Options _options;
    private readonly IntPtr _hwnd;
    private readonly TrayIcon? _tray;
    private bool _quitting;
    private bool _toldAboutTray;
    private string? _lastDiagnostics;

    public MainWindow(Options options)
    {
        _options = options;
        var accent = Application.Current.Resources.TryGetValue("SystemAccentColor", out var a) && a is Color c
            ? c
            : Color.FromArgb(0xff, 0x00, 0x67, 0xc0);
        ViewModel = new MainViewModel(DispatcherQueue, options, accent);
        InitializeComponent();
        _hwnd = WinRT.Interop.WindowNative.GetWindowHandle(this);

        if (options.Theme is "light" or "dark")
            Root.RequestedTheme = options.Theme == "light" ? ElementTheme.Light : ElementTheme.Dark;

        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.TitleBar.PreferredHeightOption = TitleBarHeightOption.Tall;
        var icon = Path.Combine(AppContext.BaseDirectory, "anniaudio.ico");
        if (File.Exists(icon)) AppWindow.SetIcon(icon);
        if (options.Screenshot is null)
            SystemBackdrop = new MicaBackdrop();
        else
            PlainBackground.Visibility = Visibility.Visible;

        // A screenshot is tall enough for everything to show.
        var scale = GetDpiForWindow(_hwnd) / 96.0;
        var height = options.Screenshot is null ? HeightDip : 1160;
        AppWindow.Resize(new SizeInt32((int)(WidthDip * scale), (int)(height * scale)));

        if (options.Tray)
        {
            _tray = new TrayIcon(_hwnd, icon, Text.Get("AppName")) { BuildMenu = TrayMenu };
            _tray.Activated += ShowFromTray;
            AppWindow.Closing += OnClosing;
            ViewModel.StartBackground();
        }

        ViewModel.PropertyChanged += OnViewModelChanged;
        UpdateStatusDot();
        Root.Loaded += OnLoaded;
        Closed += async (_, _) =>
        {
            _tray?.Dispose();
            await ViewModel.DisposeAsync();
        };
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

    public void ShowFromTray()
    {
        AppWindow.Show();
        Activate();
        SetForegroundWindow(_hwnd);
        _ = ViewModel.SetVisibleAsync(true);
    }

    private void HideToTray()
    {
        AppWindow.Hide();
        _ = ViewModel.SetVisibleAsync(false);
        if (_toldAboutTray) return;
        _toldAboutTray = true;
        _tray?.Notify(Text.Get("TrayHiddenTitle"), Text.Get("TrayHiddenText"));
    }

    public void Quit()
    {
        _quitting = true;
        Close();
        Application.Current.Exit();
    }

    private void OnClosing(AppWindow sender, AppWindowClosingEventArgs args)
    {
        if (_quitting) return;
        args.Cancel = true; // closing the window keeps AnniAudio in the tray
        HideToTray();
    }

    private IReadOnlyList<TrayIcon.MenuItem> TrayMenu()
    {
        var items = new List<TrayIcon.MenuItem> { new(Text.Get("TrayOpen"), ShowFromTray) { Default = true } };
        var scenes = ViewModel.KnownScenes;
        if (scenes.Count > 0)
        {
            items.Add(new(Text.Get("TrayScenes"))
            {
                Children = scenes.Select(s => new TrayIcon.MenuItem(s, () => _ = ViewModel.ApplySceneAsync(s))).ToList(),
            });
        }
        items.Add(TrayIcon.MenuItem.Line);
        items.Add(new(Text.Get("TrayDiagnostics"), () => _ = CopyDiagnosticsAsync(fromTray: true)));
        items.Add(TrayIcon.MenuItem.Line);
        items.Add(new(Text.Get("TrayQuit"), Quit));
        return items;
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
        if (e.PropertyName != nameof(MainViewModel.Connection)) return;
        UpdateStatusDot();
        if (_tray is not null) _tray.Tip = $"{Text.Get("AppName")} · {ViewModel.ConnectionText}";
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

    private void OnNoticeClosed(InfoBar sender, object args) => ViewModel.Notice = "";

    private async void OnCopyDiagnostics(object sender, RoutedEventArgs e) => await CopyDiagnosticsAsync(fromTray: false);

    // The report goes to the clipboard and into a file; the user decides
    // where it goes from there.
    private async Task CopyDiagnosticsAsync(bool fromTray)
    {
        DiagnosticsButton.IsEnabled = false;
        try
        {
            using var api = new MixerApi(_options.Port, _options.ApiKey);
            var report = await Diagnostics.BuildAsync(api);
            var file = Diagnostics.Save(report);
            _lastDiagnostics = file;
            var package = new DataPackage();
            package.SetText(report);
            Clipboard.SetContent(package);
            Clipboard.Flush(); // stays on the clipboard after AnniAudio quits
            var kb = Math.Max(1, report.Length / 1024);
            ViewModel.Message = "";
            ViewModel.Notice = Text.Format("DiagnosticsCopied", kb, file);
            if (fromTray) _tray?.Notify(Text.Get("DiagnosticsCopiedTitle"), Text.Format("DiagnosticsCopiedShort", kb));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or COMException)
        {
            ViewModel.Message = ex.Message;
        }
        finally
        {
            DiagnosticsButton.IsEnabled = true;
        }
    }

    private void OnOpenDiagnosticsFolder(object sender, RoutedEventArgs e)
    {
        if (_lastDiagnostics is null) return;
        Process.Start(new ProcessStartInfo("explorer.exe", $"/select,\"{_lastDiagnostics}\"") { UseShellExecute = true });
    }

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hwnd);

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hwnd);
}
