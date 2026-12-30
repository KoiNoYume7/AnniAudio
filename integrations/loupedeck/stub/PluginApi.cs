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

// A stand-in for Logi's PluginApi.dll, written from the plugin's side: only what
// the plugin uses, and nothing behind it. GitHub's machines have no Logi Plugin
// Service, so CI builds the plugin against this to see that it still compiles
// (-p:PluginApiDir=...). It is never shipped and never loaded. A build on a PC
// with the Logi Plugin Service uses the real one.

namespace Loupedeck
{
    using System;
    using System.IO;
    using System.Reflection;

    public enum PluginStatus { Unknown, Normal, Warning, Error }

    public enum ClientApplicationStatus { Unknown, Installed, NotInstalled }

    public enum PluginImageSize { None, Width60, Width90 }

    public class PluginLogFile
    {
        public void Verbose(String text) { }
        public void Verbose(Exception ex, String text) { }
        public void Info(String text) { }
        public void Info(Exception ex, String text) { }
        public void Warning(String text) { }
        public void Warning(Exception ex, String text) { }
        public void Error(String text) { }
        public void Error(Exception ex, String text) { }
    }

    public class BitmapImage { }

    public abstract class ClientApplication
    {
        protected virtual String GetProcessName() => "";
        protected virtual String GetBundleName() => "";
        public virtual ClientApplicationStatus GetApplicationStatus() => ClientApplicationStatus.Unknown;
    }

    public abstract class Plugin
    {
        public virtual Boolean UsesApplicationApiOnly => false;
        public virtual Boolean HasNoApplication => false;
        public PluginStatus PluginStatus => PluginStatus.Unknown;
        public PluginLogFile Log { get; } = new PluginLogFile();
        public Assembly Assembly => this.GetType().Assembly;
        public virtual void Load() { }
        public virtual void Unload() { }
        protected void OnPluginStatusChanged(PluginStatus status, String message) { }
    }

    public abstract class PluginDynamicAction
    {
        public Plugin Plugin => null;
        protected virtual Boolean OnLoad() => true;
        protected virtual Boolean OnUnload() => true;
        protected virtual void RunCommand(String actionParameter) { }
        protected virtual String GetCommandDisplayName(String actionParameter, PluginImageSize imageSize) => null;
        protected void AddParameter(String name, String displayName, String groupName) { }
        protected void RemoveParameter(String name) { }
        protected void ActionImageChanged() { }
        protected void ActionImageChanged(String actionParameter) { }
    }

    public abstract class PluginDynamicCommand : PluginDynamicAction { }

    public abstract class PluginDynamicAdjustment : PluginDynamicAction
    {
        protected PluginDynamicAdjustment(Boolean hasReset) { }
        protected virtual void ApplyAdjustment(String actionParameter, Int32 diff) { }
        protected virtual String GetAdjustmentValue(String actionParameter) => null;
        protected void AdjustmentValueChanged() { }
        protected void AdjustmentValueChanged(String actionParameter) { }
    }

    public static class Extensions
    {
        public static void CheckNullArgument(this Object value, String name) => ArgumentNullException.ThrowIfNull(value, name);

        // On the plugin's assembly: the files embedded in it.
        public static String[] GetFilesInFolder(this Assembly assembly, String folderName) => null;
        public static String FindFileOrThrow(this Assembly assembly, String fileName) => null;
        public static String[] FindFiles(this Assembly assembly, String regexPattern) => null;
        public static Stream GetStream(this Assembly assembly, String resourceName) => null;
        public static String ReadTextFile(this Assembly assembly, String resourceName) => null;
        public static Byte[] ReadBinaryFile(this Assembly assembly, String resourceName) => null;
        public static BitmapImage ReadImage(this Assembly assembly, String resourceName) => null;
        public static void ExtractFile(this Assembly assembly, String resourceName, String filePath) { }
    }
}
