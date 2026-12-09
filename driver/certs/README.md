<!--
AnniAudio - system-wide audio mixer for Windows 11
Copyright (C) 2026 KoiNoYume7
SPDX-License-Identifier: GPL-3.0-or-later
-->

# driver/certs/

This folder holds code-signing certificates for local development builds.
**Never commit .pfx, .cer, .p12, or thumbprint.txt files — these are gitignored, but any other certificate artifacts should also stay uncommitted.**

## Expected files

| File | Description |
|------|-------------|
| `AnniAudio.pfx` | PKCS#12 certificate + private key used by signtool |
| `AnniAudio.cer` | Public certificate exported from the PFX (optional, for trust store import) |

## Setup

1. Copy your `.pfx` here and rename it `AnniAudio.pfx`
2. Set the password as an environment variable:
   ```powershell
   $env:ANNI_CERT_PASSWORD = "your-password-here"
   ```
3. Run the one-time trust store import (see `driver/tools/install-cert.ps1`)

Build scripts derive the certificate thumbprint from `driver/certs/AnniAudio.cer` (or `.pfx` with
`$env:ANNI_CERT_PASSWORD`). You can override it with `$env:ANNI_CERT_THUMBPRINT` or by
creating `driver/certs/thumbprint.txt` containing the SHA-1 thumbprint.

For CI / release builds, attestation signing via the Windows Hardware Dev Center
is used instead — no local cert needed.
