# AnniAudio - system-wide audio mixer for Windows 11
# Copyright (C) 2026 KoiNoYume7
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

#Requires -Version 7.0

# Anni Dev Environment Setup
# --------------------------
# Template for bootstrapping a fresh Windows dev machine.
# Copy `dev_setup.bat` and `dev_setup.ps1` to a project root and edit the
# `$script:Components` list and `$script:PythonVenv` (or `$script:PythonPackages`) below. Logging and the
# banner come from the shared modules in ..\Anni\powershell (or $env:ANNI_ROOT).
#
# Usage:
#   .\dev_setup.bat                (interactive, prompts before each install)
#   .\dev_setup.ps1 -Unattended    (install without asking, no pause at end)
#   .\dev_setup.ps1 -CheckOnly     (report what is missing, do not install)
#   .\dev_setup.ps1 -Quiet         (INFO-level log only, hides DEBUG detail)
#   .\dev_setup.ps1 -AnniRoot <dir> (the Anni checkout; default $env:ANNI_ROOT, then ..\Anni)

[CmdletBinding()]
param(
    [switch]$CheckOnly,
    [switch]$Unattended,
    [switch]$Quiet,
    [string]$AnniRoot
)

# The elevated copy started below gets a fresh environment, so ANNI_ROOT is
# passed on as a parameter.
if (-not $AnniRoot -and $env:ANNI_ROOT) { $AnniRoot = $env:ANNI_ROOT }

# ------- Section: Self-elevation ------- #

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-IsAdmin) -and -not $CheckOnly) {
    Write-Host 'This setup needs administrator privileges. Requesting elevation...' -ForegroundColor Yellow
    $params = @{} + $PSBoundParameters
    if ($AnniRoot) { $params['AnniRoot'] = $AnniRoot }
    $argList = $params.GetEnumerator() | ForEach-Object {
        $k = $_.Key
        $v = $_.Value
        if ($v -is [switch]) { "-$k" } else { "-$k `"$v`"" }
    }
    Start-Process -FilePath 'pwsh' -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" $argList" -Verb runAs
    exit
}

$ErrorActionPreference = 'Stop'

# ------- Section: AnniLog bootstrap ------- #

# The shared PowerShell modules live in the Anni repository next to this one
# (..\Anni\powershell); ANNI_ROOT points elsewhere if it is cloned elsewhere.
$anniRoot = if ($AnniRoot) { $AnniRoot } else { Join-Path $PSScriptRoot '..' 'Anni' }
$anniLogPath = Join-Path $anniRoot 'powershell' 'AnniLog' 'AnniLog.psd1'
if (Test-Path $anniLogPath) {
    Import-Module $anniLogPath -Force
} else {
    # Console-only fallback so the script still runs if the module is missing.
    function Write-AnniLog { param([string]$Level = 'INFO', [string]$Message) Write-Host "[$Level] $Message" }
    function Close-AnniLog {}
    function Initialize-AnniLog { param([string]$LogFilePath, [string]$LogLevel, [switch]$EnableStopwatch) }
    Write-Warning "AnniLog module not found at $anniLogPath (clone the Anni repo next to this one); logging to console only."
}

$script:ProjectName = 'AnniAudio'     # Change to your project name
$logDir = Join-Path $PSScriptRoot 'logs'
$script:LogFile = Join-Path $logDir "dev-setup-$($script:ProjectName.ToLower())-$(Get-Date -Format 'yyyyMMdd-HHmmss').log"
$logLevel = if ($Quiet) { 'INFO' } else { 'DEBUG' }
Initialize-AnniLog -LogFilePath $script:LogFile -LogLevel $logLevel -EnableStopwatch

Write-AnniLog -Level DEBUG -Message "PSScriptRoot: $PSScriptRoot"
Write-AnniLog -Level DEBUG -Message "CheckOnly: $CheckOnly"
Write-AnniLog -Level DEBUG -Message "Unattended: $Unattended"
Write-AnniLog -Level DEBUG -Message "Quiet: $Quiet"

# ------- Section: Helpers ------- #

function Find-DevExe {
    <#
    .SYNOPSIS
        Finds an executable on PATH or in standard install locations.
    #>
    param(
        [Parameter(Mandatory)]
        [string]$Name,

        [Parameter(Mandatory)]
        [string[]]$Candidates
    )

    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) {
        Write-AnniLog -Level DEBUG -Message "$Name found on PATH: $($cmd.Source)"
        return $cmd.Source
    }

    foreach ($candidate in $Candidates) {
        if (Test-Path $candidate) {
            Write-AnniLog -Level DEBUG -Message "$Name not on PATH, found at: $candidate"
            return $candidate
        }
    }

    Write-AnniLog -Level DEBUG -Message "$Name not found on PATH or in: $($Candidates -join ', ')"
    return $null
}

function Resolve-DevPython {
    <#
    .SYNOPSIS
        Returns the newest Python interpreter on the machine (any version), or $null.
    #>
    $candidates = @()

    # `python` on PATH (skip the Microsoft Store alias stub)
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch 'WindowsApps') { $candidates += $cmd.Source }

    # `py -3` resolves to the newest registered Python 3
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        $exe = & py -3 -c "import sys; print(sys.executable)" 2>$null
        if ($exe) { $candidates += "$exe".Trim() }
    }

    # Standard install dirs (per-user and machine-wide)
    $candidates += @(Get-ChildItem "$env:LocalAppData\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object FullName)
    $candidates += @(Get-ChildItem "${env:ProgramFiles}\Python3*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object FullName)

    $found = foreach ($exe in ($candidates | Select-Object -Unique)) {
        $ver = & $exe -c "import sys; print('{0}.{1}'.format(*sys.version_info[:2]))" 2>$null
        if ($ver) {
            $parts = "$ver".Trim() -split '\.'
            Write-AnniLog -Level DEBUG -Message "python candidate: $exe ($ver)"
            [pscustomobject]@{ Exe = $exe; Major = [int]$parts[0]; Minor = [int]$parts[1] }
        }
    }

    return $found | Sort-Object Major, Minor -Descending | Select-Object -First 1
}

# ------- Section: Project configuration ------- #

# Edit this list to match the stack your project needs.
# Each component needs:
#   Name        - Human-readable name
#   WingetId    - winget package ID (used for install)
#   Test        - ScriptBlock that returns $true if the component is already present
$script:Components = @(
    @{
        Name     = 'Git'
        WingetId = 'Git.Git'
        Test     = {
            $git = Find-DevExe 'git' @(
                "$env:ProgramFiles\Git\cmd\git.exe",
                "${env:ProgramFiles(x86)}\Git\cmd\git.exe"
            )
            if (-not $git) { return $false }
            $ver = & $git --version 2>&1
            Write-AnniLog -Level DEBUG -Message "git --version returned: $ver"
            return $true
        }
    }
    @{
        Name     = 'Python 3.11+'
        WingetId = 'Python.Python.3.13'   # or 'Microsoft.Python.3.12' if you prefer
        Test     = {
            # >=3.11 because the anniaudio package (pyproject.toml) requires it. The resolved
            # interpreter is stored in $script:PythonExe for the pip stage.
            $script:PythonExe = $null
            $best = Resolve-DevPython
            if (-not $best) { Write-AnniLog -Level DEBUG -Message 'no python interpreter found'; return $false }
            Write-AnniLog -Level DEBUG -Message "newest python: $($best.Exe) ($($best.Major).$($best.Minor))"
            if ($best.Major -lt 3 -or $best.Minor -lt 11) {
                Write-AnniLog -Level DEBUG -Message "python $($best.Major).$($best.Minor) is below required 3.11"
                return $false
            }
            $script:PythonExe = $best.Exe
            return $true
        }
    }
    @{
        # The Logi Plugin Service runs on .NET 10, so the Loupedeck plugin must too.
        Name     = '.NET 10 SDK'
        WingetId = 'Microsoft.DotNet.SDK.10'
        Test     = {
            $dotnet = Find-DevExe 'dotnet' @(
                "$env:ProgramFiles\dotnet\dotnet.exe",
                "${env:ProgramFiles(x86)}\dotnet\dotnet.exe"
            )
            if (-not $dotnet) { return $false }
            $sdks = & $dotnet --list-sdks 2>&1
            Write-AnniLog -Level DEBUG -Message "dotnet --list-sdks returned:`n$($sdks -join "`n")"
            return [bool]($sdks | Select-String -Pattern '^10\.')
        }
    }
    @{
        Name     = 'Visual Studio Build Tools 2022 (C++)'
        WingetId = 'Microsoft.VisualStudio.2022.BuildTools'
        Test     = {
            # The bare BuildTools package installs no workloads; C++ builds need the
            # VC toolset, so check for the component, not just any VS instance.
            $vsWhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
            if (-not (Test-Path $vsWhere)) { Write-AnniLog -Level DEBUG -Message "vswhere.exe not found at $vsWhere"; return $false }
            $installs = & $vsWhere -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -format json | ConvertFrom-Json
            Write-AnniLog -Level DEBUG -Message "vswhere (with VC.Tools) found $($installs.Count) installation(s): $(($installs | ForEach-Object { $_.displayName }) -join ', ')"
            return [bool]($installs -and $installs.Count -gt 0)
        }
        Install  = {
            # If a VS instance exists but lacks the C++ workload, modify it in place;
            # otherwise install BuildTools with the workload via winget --override.
            $vsWhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
            $setup   = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\setup.exe"
            $workload = 'Microsoft.VisualStudio.Workload.VCTools'

            $installs = @(& $vsWhere -products * -format json | ConvertFrom-Json)
            if ($installs.Count -gt 0 -and (Test-Path $setup)) {
                $path = $installs[0].installationPath
                Write-AnniLog -Level INFO -Message "VS instance found at $path - adding VCTools workload via setup.exe modify"
                # NB: setup.exe modify does NOT accept --wait (bootstrapper-only arg).
                $setupArgs = @('modify', '--installPath', $path, '--add', $workload, '--includeRecommended', '--norestart')
                $setupArgs += if ($Unattended) { '--quiet' } else { '--passive' }
                $code = Invoke-DevCommand -FilePath $setup -ArgumentList $setupArgs
                return ($code -eq 0)
            }

            $code = Invoke-DevCommand -FilePath 'winget' -ArgumentList @(
                'install', '--id', 'Microsoft.VisualStudio.2022.BuildTools',
                '--source', 'winget',
                '--accept-package-agreements', '--accept-source-agreements',
                '--override', "--wait --quiet --add $workload --includeRecommended --norestart",
                '--verbose-logs'
            )
            return ($code -eq 0)
        }
    }
    @{
        Name     = 'Windows SDK'
        WingetId = 'Microsoft.WindowsSDK.10.0.26100'  # Adjust to latest stable ID as needed
        Test     = {
            $kitRoot = "${env:ProgramFiles(x86)}\Windows Kits\10\bin"
            $found = Test-Path $kitRoot
            if ($found) { Write-AnniLog -Level DEBUG -Message "Windows SDK found at $kitRoot" } else { Write-AnniLog -Level DEBUG -Message "Windows SDK not found at $kitRoot" }
            return $found
        }
    }
    @{
        Name     = 'CMake'
        WingetId = 'Kitware.CMake'
        Test     = {
            $cmake = Find-DevExe 'cmake' @(
                "$env:ProgramFiles\CMake\bin\cmake.exe",
                "${env:ProgramFiles(x86)}\CMake\bin\cmake.exe"
            )
            if (-not $cmake) { return $false }
            $ver = & $cmake --version 2>&1 | Select-Object -First 1
            Write-AnniLog -Level DEBUG -Message "cmake --version returned: $ver"
            return $true
        }
    }
)

# Optional: the project's Python environment. A virtual environment at Path,
# created from the newest Python (>=3.11) with --system-site-packages, and
# `pip install <Install>` run in it. Ready when `import <Check>` succeeds.
# This is the same .venv that anniaudio.bat creates on its first start, with
# the shared Anni package and AnniAudio (plus its dev tools) installed editable;
# the package list itself lives in pyproject.toml. Set to $null to use
# $PythonPackages instead.
$script:PythonVenv = @{
    Path    = Join-Path $PSScriptRoot '.venv'
    Install = @('-e', $anniRoot, '-e', "$PSScriptRoot\.[dev]")
    Check   = 'anni, anniaudio, textual, httpx, pytest, ruff, mypy'
}

# Optional, for projects without a venv: pip packages installed into the newest
# Python interpreter (>=3.11) itself. Each entry maps the pip package name to
# the module name used for the presence check:
#   @{ Pip = 'windows-curses'; Import = 'curses' }
$script:PythonPackages = @()

# ------- Section: External command runner ------- #

function Invoke-DevCommand {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)]
        [string]$FilePath,

        [Parameter(Mandatory)]
        [string[]]$ArgumentList
    )

    $cmdLine = "$FilePath $($ArgumentList -join ' ')"
    Write-AnniLog -Level INFO -Message "Running: $cmdLine"

    # Stream the command's output through Write-AnniLog so it lands on the
    # console AND inside the log file.
    & $FilePath @ArgumentList 2>&1 | ForEach-Object {
        $line = if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message } else { $_ }
        Write-AnniLog -Level INFO -Message "  $line"
    }

    return $LASTEXITCODE
}

# ------- Section: Component checks & install ------- #

function Test-DevComponent {
    param([hashtable]$Component)
    Write-AnniLog -Level INFO -Message "Checking $($Component.Name)..."
    $result = & $Component.Test
    Write-AnniLog -Level DEBUG -Message "Test for $($Component.Name) returned: $result"
    return $result
}

function Install-DevComponent {
    param([hashtable]$Component)

    if (-not $Unattended -and -not $CheckOnly) {
        $choice = Read-Host "Install $($Component.Name) via winget? [Y/n]"
        if ($choice -and $choice.ToLower() -eq 'n') {
            Write-AnniLog -Level WARNING -Message "$($Component.Name) skipped by user."
            return $false
        }
    }

    if ($CheckOnly) {
        Write-AnniLog -Level WARNING -Message "$($Component.Name) is missing. Use -Unattended to install."
        return $false
    }

    Write-AnniLog -Level INFO -Message "Installing $($Component.Name) ($($Component.WingetId))..."
    try {
        if ($Component.Install) {
            $result = & $Component.Install
            Write-AnniLog -Level DEBUG -Message "Install for $($Component.Name) returned: $result"
            return [bool]$result
        }

        $wingetArgs = @(
            'install',
            '--id', $Component.WingetId,
            '--source', 'winget',
            '--accept-package-agreements',
            '--accept-source-agreements',
            '--verbose-logs'
        )

        if ($Unattended) {
            $wingetArgs += '--silent'
        }

        $exitCode = Invoke-DevCommand -FilePath 'winget' -ArgumentList $wingetArgs

        if ($exitCode -ne 0) {
            Write-AnniLog -Level ERROR -Message "winget install for $($Component.Name) returned $exitCode."
            return $false
        }

        Write-AnniLog -Level SUCCESS -Message "$($Component.Name) installed."
        return $true
    }
    catch {
        Write-AnniLog -Level ERROR -Message "Failed to install $($Component.Name): $_"
        return $false
    }
}

function Resolve-SetupPython {
    # Re-resolve the interpreter in case Python was installed above and this
    # shell's PATH predates it.
    if (-not $script:PythonExe) {
        $best = Resolve-DevPython
        if ($best -and $best.Major -ge 3 -and $best.Minor -ge 11) { $script:PythonExe = $best.Exe }
    }
    return [bool]$script:PythonExe
}

function Install-PythonVenv {
    $venv = $script:PythonVenv
    $venvPy = Join-Path $venv.Path 'Scripts\python.exe'

    if (Test-Path $venvPy) {
        & $venvPy -c "import $($venv.Check)" *> $null
        if ($LASTEXITCODE -eq 0) {
            Write-AnniLog -Level SUCCESS -Message "Python environment $($venv.Path) is ready."
            return
        }
        Write-AnniLog -Level WARNING -Message "Python environment $($venv.Path) is incomplete (import $($venv.Check) failed)."
    } else {
        Write-AnniLog -Level WARNING -Message "Python environment $($venv.Path) does not exist yet."
    }

    if (-not (Test-Path (Join-Path $anniRoot 'pyproject.toml'))) {
        Write-AnniLog -Level ERROR -Message "The shared Anni package was not found at $anniRoot. Clone it next to this project (or set ANNI_ROOT), then run this again."
        $script:MissingPythonPackages = @('.venv')
        return
    }
    if ($CheckOnly) {
        Write-AnniLog -Level INFO -Message "Would set up $($venv.Path): pip install $($venv.Install -join ' ')"
        $script:MissingPythonPackages = @('.venv')
        return
    }
    if (-not (Resolve-SetupPython)) {
        Write-AnniLog -Level WARNING -Message 'No Python >= 3.11 found; skipping the Python environment.'
        $script:MissingPythonPackages = @('.venv')
        return
    }
    if (-not $Unattended) {
        $choice = Read-Host "Set up the Python environment in $($venv.Path)? [Y/n]"
        if ($choice -and $choice.ToLower() -eq 'n') {
            Write-AnniLog -Level WARNING -Message 'Python environment skipped by user.'
            $script:MissingPythonPackages = @('.venv')
            return
        }
    }

    if (-not (Test-Path $venvPy)) {
        $exitCode = Invoke-DevCommand -FilePath $script:PythonExe -ArgumentList @('-m', 'venv', '--system-site-packages', $venv.Path)
        if ($exitCode -ne 0 -or -not (Test-Path $venvPy)) {
            Write-AnniLog -Level ERROR -Message "Could not create $($venv.Path)."
            $script:MissingPythonPackages = @('.venv')
            return
        }
    }
    $exitCode = Invoke-DevCommand -FilePath $venvPy -ArgumentList (@('-m', 'pip', 'install') + $venv.Install)
    if ($exitCode -ne 0) {
        Write-AnniLog -Level ERROR -Message "pip install into $($venv.Path) failed."
        $script:MissingPythonPackages = @('.venv')
    } else {
        Write-AnniLog -Level SUCCESS -Message "Python environment $($venv.Path) is ready."
    }
}

function Install-PythonPackages {
    if ($script:PythonPackages.Count -eq 0) {
        Write-AnniLog -Level INFO -Message 'No Python packages configured in $PythonPackages.'
        return
    }

    if (-not (Resolve-SetupPython)) {
        Write-AnniLog -Level WARNING -Message 'No Python >= 3.11 found; skipping Python packages.'
        return
    }
    Write-AnniLog -Level INFO -Message "Using Python at $script:PythonExe for pip packages."

    $missing = @()
    foreach ($pkg in $script:PythonPackages) {
        $pipName = if ($pkg -is [string]) { $pkg } else { $pkg.Pip }
        $import  = if ($pkg -is [string]) { $pkg -replace '-', '_' } else { $pkg.Import }

        & $script:PythonExe -c "import $import" *> $null
        if ($LASTEXITCODE -eq 0) {
            Write-AnniLog -Level SUCCESS -Message "Python package '$pipName' already installed."
        } else {
            Write-AnniLog -Level WARNING -Message "Python package '$pipName' is missing (import $import failed)."
            $missing += $pipName
        }
    }

    if ($missing.Count -eq 0) { return }

    if ($CheckOnly) {
        Write-AnniLog -Level INFO -Message "Python packages to install: $($missing -join ', ')"
        $script:MissingPythonPackages = $missing
        return
    }

    if (-not $Unattended) {
        $choice = Read-Host "Install missing Python packages ($($missing -join ', '))? [Y/n]"
        if ($choice -and $choice.ToLower() -eq 'n') {
            Write-AnniLog -Level WARNING -Message 'Python packages skipped by user.'
            $script:MissingPythonPackages = $missing
            return
        }
    }

    foreach ($pipName in $missing) {
        $exitCode = Invoke-DevCommand -FilePath $script:PythonExe -ArgumentList @('-m', 'pip', 'install', $pipName)
        if ($exitCode -ne 0) {
            Write-AnniLog -Level ERROR -Message "pip install $pipName failed."
            $script:MissingPythonPackages += $pipName
        } else {
            Write-AnniLog -Level SUCCESS -Message "pip install $pipName completed."
        }
    }
}

# ------- Section: Main ------- #

$exitCode = 0

try {
    # Banner
    $artPath = Join-Path $anniRoot 'powershell' 'AnniArt' 'AnniArt.psd1'
    Write-AnniLog -Level DEBUG -Message "Looking for AnniArt at: $artPath"
    if (Test-Path $artPath) {
        Import-Module $artPath -Force
        Show-AnniArt
    } else {
        Write-AnniLog -Level WARNING -Message 'AnniArt not found; skipping banner.'
    }

    Write-Host ''
    Write-AnniLog -Level INFO -Message "Setting up dev environment for $ProjectName..."
    Write-AnniLog -Level INFO -Message "Logging to: $LogFile"

    if ($CheckOnly)   { Write-AnniLog -Level INFO -Message 'Running in check-only mode.' }
    if ($Unattended)  { Write-AnniLog -Level INFO -Message 'Running unattended; installs will not prompt.' }
    if ($Quiet)       { Write-AnniLog -Level INFO -Message 'Running quiet; DEBUG detail suppressed.' }

    $present = 0
    $missing = 0
    $installed = 0
    $skipped = 0
    $script:MissingPythonPackages = @()

    foreach ($component in $script:Components) {
        if (Test-DevComponent -Component $component) {
            Write-AnniLog -Level SUCCESS -Message "$($component.Name) is already present."
            $present++
        } else {
            $missing++
            $result = Install-DevComponent -Component $component
            if ($result) {
                $installed++
            } else {
                $skipped++
            }
        }
    }

    if ($script:PythonVenv) { Install-PythonVenv } else { Install-PythonPackages }
    $skipped += $script:MissingPythonPackages.Count

    # ------- Section: Summary ------- #

    Write-Host ''
    Write-AnniLog -Level INFO -Message '--- Setup summary ---'
    Write-AnniLog -Level INFO -Message "Already present : $present"
    Write-AnniLog -Level INFO -Message "Missing         : $missing"
    Write-AnniLog -Level INFO -Message "Installed       : $installed"
    Write-AnniLog -Level INFO -Message "Skipped/failed  : $skipped"
    Write-AnniLog -Level INFO -Message "Log file        : $LogFile"

    if ($skipped -gt 0) {
        Write-AnniLog -Level WARNING -Message 'Some components were skipped or failed. Check the log above.'
        $exitCode = 1
    } else {
        Write-AnniLog -Level SUCCESS -Message 'Dev environment is ready.'
    }
}
catch {
    Write-AnniLog -Level ERROR -Message "Unhandled error: $_"
    $exitCode = 1
}
finally {
    Close-AnniLog
    if (-not $Unattended -and [Environment]::UserInteractive) {
        try { Read-Host 'Press Enter to close' | Out-Null } catch {}
    }
}

exit $exitCode
