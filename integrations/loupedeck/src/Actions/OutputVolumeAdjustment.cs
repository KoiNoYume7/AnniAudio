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

    // Dial adjustment for output master volume. One action parameter per
    // output (render endpoint) opened in the mixer, registered dynamically:
    //   turn  -> master volume up/down (2% per tick; 0-100% when the output
    //            follows its Windows volume, else 0-200%)
    //   press -> mute/unmute the output (e.g. park the speakers muted)
    public class OutputVolumeAdjustment : PluginDynamicAdjustment
    {
        private const Int32 StepPercent = 2;

        private readonly HashSet<String> _registered = new HashSet<String>();

        private AnniAudioMixerPlugin MixerPlugin => (AnniAudioMixerPlugin)this.Plugin;

        public OutputVolumeAdjustment()
            : base(hasReset: true)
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
            this.AdjustmentValueChanged();
        }

        private void SyncParameters()
        {
            var outputs = this.MixerPlugin.Mixer.Outputs;
            var live = new HashSet<String>(outputs.Select(o => o.Name));

            foreach (var stale in this._registered.Where(p => !live.Contains(p)).ToList())
            {
                this.RemoveParameter(stale);
                this._registered.Remove(stale);
            }
            foreach (var name in live)
            {
                if (this._registered.Add(name))
                {
                    this.AddParameter(name, $"{name} Master", "Outputs");
                }
            }
        }

        protected override void ApplyAdjustment(String actionParameter, Int32 diff)
        {
            if (String.IsNullOrEmpty(actionParameter))
            {
                return;
            }
            this.MixerPlugin.Mixer.NudgeOutputVolume(actionParameter, diff * StepPercent);
            this.AdjustmentValueChanged(actionParameter);
        }

        // Dial press (the adjustment's reset command): mute/unmute the output.
        protected override void RunCommand(String actionParameter)
        {
            if (String.IsNullOrEmpty(actionParameter))
            {
                return;
            }
            this.MixerPlugin.Mixer.ToggleOutputMute(actionParameter);
            this.AdjustmentValueChanged(actionParameter);
        }

        protected override String GetAdjustmentValue(String actionParameter)
        {
            var o = this.MixerPlugin.Mixer.FindOutput(actionParameter);
            if (o == null)
            {
                return this.MixerPlugin.Mixer.Connected ? "?" : "--";
            }
            return o.Muted ? "MUTE" : $"{Math.Round(o.Master)}%";
        }
    }
}
