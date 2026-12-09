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
    using System.Collections.Generic;
    using System.Linq;

    // Touch button that applies a saved scene (a named level overlay:
    // volumes, mutes, send gains, output masters). One parameter per scene
    // file in config/scenes/, registered dynamically. Press "Night" and the
    // whole mixer snaps to your night levels - instantly, no device reopen.
    public class SceneCommand : PluginDynamicCommand
    {
        private readonly HashSet<String> _registered = new HashSet<String>();

        private AnniAudioMixerPlugin MixerPlugin => (AnniAudioMixerPlugin)this.Plugin;

        public SceneCommand()
            : base()
        {
        }

        protected override Boolean OnLoad()
        {
            this.MixerPlugin.Mixer.StateChanged += this.OnMixerChanged;
            this.MixerPlugin.Mixer.ConnectionChanged += this.OnMixerChanged;
            this.SyncParameters();
            return true;
        }

        protected override Boolean OnUnload()
        {
            this.MixerPlugin.Mixer.StateChanged -= this.OnMixerChanged;
            this.MixerPlugin.Mixer.ConnectionChanged -= this.OnMixerChanged;
            return true;
        }

        private void OnMixerChanged(Object sender, EventArgs e)
        {
            this.SyncParameters();
            this.ActionImageChanged();
        }

        private void SyncParameters()
        {
            var live = new HashSet<String>(this.MixerPlugin.Mixer.Scenes);

            foreach (var stale in this._registered.Where(s => !live.Contains(s)).ToList())
            {
                this.RemoveParameter(stale);
                this._registered.Remove(stale);
            }
            foreach (var name in live)
            {
                if (this._registered.Add(name))
                {
                    this.AddParameter(name, $"Scene: {name}", "Scenes");
                }
            }
        }

        protected override void RunCommand(String actionParameter)
        {
            if (String.IsNullOrEmpty(actionParameter))
            {
                return;
            }
            this.MixerPlugin.Mixer.ApplyScene(actionParameter);
        }

        protected override String GetCommandDisplayName(String actionParameter, PluginImageSize imageSize)
            => String.IsNullOrEmpty(actionParameter) ? null : $"Scene\n{actionParameter}";
    }
}
