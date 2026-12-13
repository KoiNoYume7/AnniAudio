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
//
// Additional permission under GNU GPL version 3 section 7: if you modify
// this program, or any covered work, by linking or combining it with the
// Logi Plugin Service API (PluginApi.dll), the licensor grants you
// additional permission to convey the resulting work.

namespace Loupedeck.AnniAudioMixerPlugin
{
    using System;

    // Loupedeck plugin for the AnniAudio mixer. All actions talk to the mixer
    // control API on localhost (anniaudio-engine mixer, default port 8850) through a
    // shared MixerClient; nothing touches audio devices directly.
    public class AnniAudioMixerPlugin : Plugin
    {
        private const Int32 DefaultMixerPort = 8850;

        // Gets a value indicating whether this is an API-only plugin.
        public override Boolean UsesApplicationApiOnly => true;

        // Gets a value indicating whether this is a Universal plugin or an Application plugin.
        public override Boolean HasNoApplication => true;

        public MixerClient Mixer { get; }

        public AnniAudioMixerPlugin()
        {
            PluginLog.Init(this.Log);
            PluginResources.Init(this.Assembly);

            var port = DefaultMixerPort;
            var env = Environment.GetEnvironmentVariable("ANNIAUDIO_MIXER_PORT");
            if (!String.IsNullOrEmpty(env) && Int32.TryParse(env, out var parsed))
            {
                port = parsed;
            }
            this.Mixer = new MixerClient(port);
        }

        public override void Load()
        {
            this.Mixer.ConnectionChanged += this.OnMixerConnectionChanged;
            this.Mixer.Start();
            this.OnMixerConnectionChanged(this, EventArgs.Empty);
        }

        public override void Unload()
        {
            this.Mixer.ConnectionChanged -= this.OnMixerConnectionChanged;
            this.Mixer.Dispose();
        }

        private void OnMixerConnectionChanged(Object sender, EventArgs e)
        {
            // Fully qualified: the Plugin.PluginStatus property shadows the enum type here.
            if (this.Mixer.Connected)
            {
                this.OnPluginStatusChanged(Loupedeck.PluginStatus.Normal, null);
            }
            else
            {
                this.OnPluginStatusChanged(Loupedeck.PluginStatus.Error,
                    "AnniAudio mixer is not running. Start it with start-mixer.bat (control API port 8850).");
            }
        }
    }
}
