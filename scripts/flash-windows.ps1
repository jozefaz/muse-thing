#requires -Version 5.1
<#
.SYNOPSIS
Flashes a Muse Thing FlashThing image ZIP to a Car Thing in maskrom mode
from Windows with flashthing-cli.

.DESCRIPTION
Use this script when you want the native command-line flasher. The web flasher
in .\scripts\start-flasher.ps1 is the preferred route because it does not need
Rust or flashthing-cli.

This script:
  1. Finds the image ZIP (from -ZipPath, build output, release/, or Downloads).
  2. Prints the SHA-256 and checks an adjacent .sha256 file when one exists.
  3. Runs scripts/check-flashable-zip.mjs when Node.js 20 or newer is present.
  4. Waits for the Car Thing maskrom USB device (1b8e:c003) when needed.
  5. Runs flashthing-cli on the ZIP.

.PARAMETER ZipPath
FlashThing image ZIP to flash. When omitted, the newest matching ZIP from
build\tmp\deploy\images\superbird, release\, or Downloads is used.

.PARAMETER FlashthingCli
Path to flashthing-cli or flashthing-cli.exe. When omitted, the script looks
on PATH and in %USERPROFILE%\.cargo\bin.

.PARAMETER InstallCli
Run "cargo install flashthing-cli" when flashthing-cli is missing. Needs Rust
and cargo from https://rustup.rs.

.PARAMETER WaitSeconds
How long to wait for the maskrom device before giving up. Defaults to 60.
Use 0 to fail at once when the device is not connected.

.PARAMETER NoDeviceCheck
Skip the Windows USB device check. Use this only for dry runs or testing.

.PARAMETER SkipZipCheck
Skip the optional Node.js ZIP preflight check.

.PARAMETER DryRun
Print the image details, device status, and flash command without flashing.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1 -ZipPath .\build\tmp\deploy\images\superbird\musething-dev-image-superbird-flashthing.zip

.NOTES
Put the Car Thing in maskrom mode: unplug it, hold presets 1 and 4, plug in
USB, and release when Windows sees 1b8e:c003. Do not unplug during the flash.
On Windows the flashthing-cli USB driver support is untested; the Terbium
driver (https://driver.terbium.app/get) is the suggested driver if the device
is not found. The script cannot confirm that the flash completed unless
flashthing-cli exits successfully and the page or CLI reports success.
#>
[CmdletBinding()]
param(
    [string]$ZipPath = '',
    [string]$FlashthingCli = '',
    [switch]$InstallCli,
    [ValidateRange(0, 86400)]
    [int]$WaitSeconds = 60,
    [switch]$NoDeviceCheck,
    [switch]$SkipZipCheck,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Join-Parts {
    param(
        [string]$Base,
        [string[]]$Parts
    )
    $result = $Base
    foreach ($part in $Parts) {
        $result = Join-Path $result $part
    }
    return $result
}

function Invoke-Capture {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string[]]$Arguments = @()
    )
    $oldErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $lines = @(& $FilePath @Arguments 2>&1)
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldErrorActionPreference
    }
    $text = (($lines | ForEach-Object { "$_" }) -join "`n").Trim()
    return [pscustomobject]@{ ExitCode = $code; Output = $text }
}

function Invoke-Visible {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string[]]$Arguments = @()
    )
    $oldErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        # Send native output to the console so it does not become part of the
        # function's return value (the exit code).
        & $FilePath @Arguments | Out-Host
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldErrorActionPreference
    }
    return $code
}

function Find-Node {
    $command = Get-Command node.exe -ErrorAction SilentlyContinue
    if (-not $command) {
        $command = Get-Command node -ErrorAction SilentlyContinue
    }
    if ($command) {
        return $command.Source
    }
    return $null
}

function Resolve-ImageZip {
    param(
        [string]$RequestedPath,
        [string]$RepoRoot
    )

    if ($RequestedPath) {
        if (-not (Test-Path -LiteralPath $RequestedPath -PathType Leaf)) {
            throw "Image ZIP not found: $RequestedPath"
        }
        return (Resolve-Path -LiteralPath $RequestedPath).Path
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    $deploy = Join-Parts $RepoRoot @('build', 'tmp', 'deploy', 'images', 'superbird')
    foreach ($name in @('musething-dev-image-superbird-flashthing.zip', 'musething-prod-image-superbird-flashthing.zip')) {
        $candidates.Add((Join-Path $deploy $name))
        $candidates.Add((Join-Path (Join-Path $RepoRoot 'release') $name))
        if ($env:USERPROFILE) {
            $candidates.Add((Join-Path (Join-Path $env:USERPROFILE 'Downloads') $name))
            $candidates.Add((Join-Parts (Join-Path $env:USERPROFILE 'Downloads') @('musething', $name)))
        }
    }

    $newest = $null
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $item = Get-Item -LiteralPath $candidate
            if ($null -eq $newest -or $item.LastWriteTimeUtc -gt $newest.LastWriteTimeUtc) {
                $newest = $item
            }
        }
    }
    if ($null -eq $newest) {
        throw "No flashable image ZIP found. Build one with .\scripts\build-windows.ps1, download one from GitHub Releases, then run this script again with -ZipPath."
    }
    Write-Host "Using newest image ZIP: $($newest.FullName)"
    return $newest.FullName
}

function Test-AdjacentChecksum {
    param(
        [string]$Path,
        [string]$ActualHash
    )
    $checksumPath = "$Path.sha256"
    if (-not (Test-Path -LiteralPath $checksumPath -PathType Leaf)) {
        return
    }
    $content = Get-Content -LiteralPath $checksumPath -Raw
    if ($content -and $content -match '(?im)^\s*([0-9a-fA-F]{64})\b') {
        $expected = $Matches[1].ToLowerInvariant()
        if ($expected -ne $ActualHash) {
            throw "The image ZIP SHA-256 does not match $checksumPath. Download or build the file again."
        }
        Write-Host "SHA-256 matches $([System.IO.Path]::GetFileName($checksumPath))." -ForegroundColor Green
    } else {
        Write-Warning "Could not read a SHA-256 value from $checksumPath."
    }
}

function Invoke-ZipPreflight {
    param(
        [string]$RepoRoot,
        [string]$ImagePath
    )
    if ($SkipZipCheck) {
        Write-Host "Skipping optional ZIP preflight check (-SkipZipCheck)."
        return
    }
    $node = Find-Node
    if (-not $node) {
        Write-Host "Node.js not found; skipping optional ZIP preflight check."
        return
    }
    $versionResult = Invoke-Capture -FilePath $node -Arguments @('--version')
    $majorVersion = 0
    if ($versionResult.ExitCode -eq 0 -and $versionResult.Output -match '^v?(\d+)\.') {
        $majorVersion = [int]$Matches[1]
    }
    if ($majorVersion -lt 20) {
        Write-Host "Node.js 20 or newer not found; skipping optional ZIP preflight check."
        return
    }
    $checkScript = Join-Parts $RepoRoot @('scripts', 'check-flashable-zip.mjs')
    if (-not (Test-Path -LiteralPath $checkScript -PathType Leaf)) {
        Write-Warning "ZIP preflight script not found at $checkScript; skipping check."
        return
    }
    Write-Host "Checking ZIP metadata..."
    $result = Invoke-Capture -FilePath $node -Arguments @($checkScript, $ImagePath)
    if ($result.ExitCode -ne 0) {
        throw "The image ZIP failed the metadata check.`n$($result.Output)"
    }
    Write-Host "ZIP metadata check passed." -ForegroundColor Green
}

function Find-FlashthingCli {
    param(
        [string]$RequestedPath
    )

    if ($RequestedPath) {
        if (Test-Path -LiteralPath $RequestedPath -PathType Leaf) {
            return (Resolve-Path -LiteralPath $RequestedPath).Path
        }
        $command = Get-Command $RequestedPath -ErrorAction SilentlyContinue
        if ($command) {
            return $command.Source
        }
        return $null
    }

    foreach ($name in @('flashthing-cli.exe', 'flashthing-cli')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) {
            return $command.Source
        }
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    if ($env:USERPROFILE) {
        $candidates.Add((Join-Parts $env:USERPROFILE @('.cargo', 'bin', 'flashthing-cli.exe')))
        $candidates.Add((Join-Parts $env:USERPROFILE @('.cargo', 'bin', 'flashthing-cli')))
    }
    if ($env:HOME) {
        $candidates.Add((Join-Parts $env:HOME @('.cargo', 'bin', 'flashthing-cli')))
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}

function Install-FlashthingCli {
    $cargo = Get-Command cargo.exe -ErrorAction SilentlyContinue
    if (-not $cargo) {
        $cargo = Get-Command cargo -ErrorAction SilentlyContinue
    }
    if (-not $cargo) {
        throw "cargo was not found. Install Rust from https://rustup.rs, open a new PowerShell, or use the browser flasher: .\scripts\start-flasher.ps1"
    }
    Write-Host "Installing flashthing-cli with cargo. This can take a few minutes..."
    $code = Invoke-Visible -FilePath $cargo.Source -Arguments @('install', 'flashthing-cli')
    if ($code -ne 0) {
        throw "cargo install flashthing-cli failed with exit code $code."
    }
}

function Get-MaskromStatus {
    $pnp = Get-Command Get-PnpDevice -ErrorAction SilentlyContinue
    if (-not $pnp) {
        return [pscustomobject]@{ Supported = $false; Count = 0 }
    }
    $devices = @()
    try {
        $devices = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
            $_.InstanceId -like '*VID_1B8E&PID_C003*'
        })
    } catch {
        return [pscustomobject]@{ Supported = $false; Count = 0 }
    }
    return [pscustomobject]@{ Supported = $true; Count = $devices.Count }
}

function Wait-ForMaskrom {
    param([int]$Seconds)

    $status = Get-MaskromStatus
    if (-not $status.Supported) {
        if ($env:OS -eq 'Windows_NT') {
            Write-Warning "Could not run Get-PnpDevice. Continuing without the USB device check."
        } else {
            Write-Warning "USB device check is only available on Windows. Continuing without it."
        }
        return $true
    }
    if ($status.Count -gt 0) {
        Write-Host "Car Thing found in maskrom mode (1b8e:c003)." -ForegroundColor Green
        return $true
    }

    if ($Seconds -le 0) {
        return $false
    }
    Write-Host ""
    Write-Host "Car Thing maskrom device (1b8e:c003) is not connected yet." -ForegroundColor Yellow
    Write-Host "Unplug the Car Thing. Hold presets 1 and 4 together, plug a USB-C data cable into this laptop, then release the buttons."
    Write-Host "Waiting up to $Seconds seconds..."
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        $status = Get-MaskromStatus
        if ($status.Supported -and $status.Count -gt 0) {
            Write-Host "Car Thing found in maskrom mode (1b8e:c003)." -ForegroundColor Green
            return $true
        }
    }
    return $false
}

$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$imagePath = Resolve-ImageZip -RequestedPath $ZipPath -RepoRoot $repoRoot
$imageInfo = Get-Item -LiteralPath $imagePath
$imageHash = (Get-FileHash -LiteralPath $imagePath -Algorithm SHA256).Hash.ToLowerInvariant()

Write-Host ""
Write-Host "Image ZIP: $imagePath"
Write-Host "Size:      $([math]::Round($imageInfo.Length / 1MB, 1)) MiB"
Write-Host "SHA-256:   $imageHash"
Test-AdjacentChecksum -Path $imagePath -ActualHash $imageHash
Invoke-ZipPreflight -RepoRoot $repoRoot -ImagePath $imagePath

$cliPath = Find-FlashthingCli -RequestedPath $FlashthingCli
if (-not $cliPath -and $InstallCli) {
    Install-FlashthingCli
    $cliPath = Find-FlashthingCli -RequestedPath $FlashthingCli
}
if (-not $cliPath) {
    if ($DryRun) {
        Write-Host ""
        Write-Host "flashthing-cli is not installed. The flash command would be:"
        Write-Host "  flashthing-cli `"$imagePath`""
        Write-Host "Install Rust from https://rustup.rs, then run: cargo install flashthing-cli"
        Write-Host "Or use the browser flasher: powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1"
        return
    }
    throw "flashthing-cli was not found. Install Rust from https://rustup.rs, open a new PowerShell, and run 'cargo install flashthing-cli' (or rerun with -InstallCli). For the browser flasher, run .\scripts\start-flasher.ps1 instead."
}

Write-Host ""
Write-Host "Flash command:"
Write-Host "  `"$cliPath`" `"$imagePath`""

if ($DryRun) {
    if (-not $NoDeviceCheck) {
        $status = Get-MaskromStatus
        if ($status.Supported) {
            if ($status.Count -gt 0) {
                Write-Host "Maskrom device: found (1b8e:c003)." -ForegroundColor Green
            } else {
                Write-Host "Maskrom device: not connected yet (1b8e:c003)." -ForegroundColor Yellow
            }
        }
    }
    Write-Host "Dry run: no flash was started."
    return
}

if (-not $NoDeviceCheck) {
    $found = Wait-ForMaskrom -Seconds $WaitSeconds
    if (-not $found) {
        throw "The Car Thing was not found in maskrom mode (1b8e:c003). Unplug it, hold presets 1 and 4, plug in a USB-C data cable, release the buttons, and check the cable and port. If Windows still does not detect it, install the Terbium driver from https://driver.terbium.app/get or use the browser flasher: .\scripts\start-flasher.ps1"
    }
} else {
    Write-Host "Skipping USB device check (-NoDeviceCheck)."
}

Write-Host ""
Write-Host "Starting flash. Do not unplug the Car Thing during the write." -ForegroundColor Cyan
$exitCode = Invoke-Visible -FilePath $cliPath -Arguments @($imagePath)
if ($exitCode -ne 0) {
    throw "flashthing-cli failed with exit code $exitCode. Check the maskrom mode, cable, driver, and that no other program is using the device. You can also try the browser flasher: .\scripts\start-flasher.ps1"
}
Write-Host ""
Write-Host "flashthing-cli finished. Wait for the Car Thing to reboot, then connect with: ssh root@musething.local" -ForegroundColor Green
