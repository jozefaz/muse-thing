#requires -Version 5.1
<#
.SYNOPSIS
Runs the Windows browser flasher check with as few manual steps as possible.

.DESCRIPTION
Run this on the Windows laptop with the Car Thing unplugged and ready. The
script:
  1. Finds a local dev image ZIP, or downloads the latest dev ZIP when none is
     found. It gets the latest dev release manifest from GitHub when needed.
  2. Starts the local flasher server on localhost and opens Chrome or Edge.
  3. Uses the browser debugging port to check the latest-release card, checksum
     blocking, and the token field on the real page. It selects the ZIP in the
     page automatically.
  4. Waits for the Car Thing in maskrom mode, starts the flash, and clicks the
     page buttons that open the browser USB dialogs.
  5. Waits for the first boot, then runs the token import checks over SSH.

You still need to:
  - Paste the Muse SDK token when asked (hidden), unless you pass -TokenFile.
  - Hold presets 1 and 4 while plugging in USB when the script asks.
  - Choose the Car Thing in the browser USB dialogs.
  - Press Enter if SSH asks for the root password (it is empty).

The script does not print or save the token. It only sends it to the flasher
page over the local browser debugging connection. It checks that the activity
log does not contain the token.

.PARAMETER ZipPath
Dev image ZIP to test. When omitted, the script checks build output, release\,
Downloads, and its own download folder, newest first. If none is found, it
downloads the latest dev image from GitHub Releases.

.PARAMETER TokenFile
File containing a Muse SDK token. When omitted, the script asks for the token
with hidden input. Use this for tests or unattended runs.

.PARAMETER LatestManifest
Path to a local dev release manifest. When omitted, the script fetches the
newest release manifest from GitHub, or uses docs\flasher\latest-dev.json if
the fetch fails and that file exists.

.PARAMETER Repo
GitHub OWNER/REPO used to fetch the latest release. Defaults to
jozefaz/muse-thing.

.PARAMETER DeviceHost
SSH host name or address for the Car Thing after first boot. Defaults to
musething.local. The script also checks the IPv4 address of a Windows USB
network adapter when the default host does not answer.

.PARAMETER BrowserPath
Chrome or Edge executable to use. When omitted, the script looks for Chrome
and then Edge.

.PARAMETER Port
Local port for the flasher server. Defaults to 0, which picks a free port.

.PARAMETER MaskromWaitSeconds
How long to wait for the Car Thing maskrom USB device (1b8e:c003). Defaults to
300 seconds.

.PARAMETER BootWaitSeconds
How long to wait for SSH after the flash. Defaults to 600 seconds.

.PARAMETER FlashWaitSeconds
How long to wait for the flash to finish. Defaults to 1800 seconds.

.PARAMETER ChecksOnly
Run the latest-release card, checksum, and token-field checks in the browser,
then stop before flashing. Use this to check the page on a computer without a
Car Thing.

.PARAMETER NoDownload
Do not download the latest dev ZIP when no local dev ZIP is found.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\test-browser-flasher.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\test-browser-flasher.ps1 `
  -ZipPath .\build\tmp\deploy\images\superbird\musething-dev-image-superbird-flashthing.zip

.NOTES
This script changes Chrome or Edge remote debugging on a temporary profile. It
stops the browser and local server at the end. The real flash, token import,
and SSH checks still need a Car Thing and a Windows laptop. The script cannot
replace the Terbium USB driver or the device chooser.
#>
[CmdletBinding()]
param(
    [string]$ZipPath = '',
    [string]$TokenFile = '',
    [string]$LatestManifest = '',
    [string]$Repo = 'jozefaz/muse-thing',
    [string]$DeviceHost = 'musething.local',
    [string]$BrowserPath = '',
    [ValidateRange(0, 65535)]
    [int]$Port = 0,
    [ValidateRange(0, 86400)]
    [int]$MaskromWaitSeconds = 300,
    [ValidateRange(0, 86400)]
    [int]$BootWaitSeconds = 600,
    [ValidateRange(0, 86400)]
    [int]$FlashWaitSeconds = 1800,
    [switch]$ChecksOnly,
    [switch]$NoDownload
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:TokenPattern = '^mgst_[A-Za-z0-9_-]{42}[AEIMQUYcgkosw048]$'
$script:Secrets = @()
$script:CdpState = $null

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

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Check {
    param([string]$Message)
    Write-Host ("  [ok] " + $Message) -ForegroundColor Green
}

function Protect-Text {
    param([string]$Text)
    if ($null -eq $Text) {
        return ''
    }
    $safe = $Text
    foreach ($secret in $script:Secrets) {
        if ($secret -and $safe.Contains($secret)) {
            $safe = $safe.Replace($secret, '<redacted>')
        }
    }
    return $safe
}

function Assert-Check {
    param(
        [bool]$Condition,
        [string]$Message
    )
    if (-not $Condition) {
        throw $Message
    }
}

function Get-Prop {
    param(
        $Object,
        [string]$Name
    )
    if ($null -eq $Object) {
        return $null
    }
    $property = $Object.PSObject.Properties[$Name]
    if ($property) {
        return $property.Value
    }
    return $null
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

function Get-HostExe {
    try {
        $path = (Get-Process -Id $PID).Path
        if ($path) {
            return $path
        }
    } catch {
        # Fall through to a command lookup.
    }
    if ($env:OS -eq 'Windows_NT') {
        $command = Get-Command powershell.exe -ErrorAction SilentlyContinue
        if ($command) {
            return $command.Source
        }
    }
    $command = Get-Command pwsh -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }
    throw 'Could not find the PowerShell executable to start the flasher server.'
}

function Get-TestDownloadDir {
    $base = $env:TEMP
    if (-not $base) {
        $base = [System.IO.Path]::GetTempPath()
    }
    return (Join-Path $base 'musething-flasher-test')
}

function Find-Gh {
    foreach ($name in @('gh.exe', 'gh')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) {
            return $command.Source
        }
    }
    return $null
}

function Get-FreeTcpPort {
    $listener = $null
    try {
        $listener = New-Object System.Net.Sockets.TcpListener -ArgumentList ([System.Net.IPAddress]::Loopback), 0
        $listener.Start()
        return ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    } finally {
        if ($listener) {
            $listener.Stop()
        }
    }
}

function Test-HttpReady {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Get-GitHubHeaders {
    $headers = @{
        Accept       = 'application/vnd.github+json'
        'User-Agent' = 'musething-flasher-test'
    }
    $token = $env:GITHUB_TOKEN
    if (-not $token) {
        $token = $env:GH_TOKEN
    }
    if ($token) {
        $headers['Authorization'] = "Bearer $token"
    }
    return $headers
}

function Get-LatestDevReleaseManifest {
    param(
        [string]$Repository,
        [string]$Destination
    )

    $gh = Find-Gh
    $releases = $null
    $source = ''
    if ($gh) {
        $result = Invoke-Capture -FilePath $gh -Arguments @('api', "repos/$Repository/releases?per_page=30")
        if ($result.ExitCode -eq 0 -and $result.Output) {
            try {
                $parsed = $result.Output | ConvertFrom-Json
                if ($parsed) {
                    $releases = @($parsed)
                    $source = 'gh'
                }
            } catch {
                $releases = $null
            }
        }
    }
    if ($null -eq $releases) {
        $uri = "https://api.github.com/repos/$Repository/releases?per_page=30"
        try {
            $releases = @(Invoke-RestMethod -Uri $uri -Headers (Get-GitHubHeaders) -UseBasicParsing -TimeoutSec 30)
        } catch {
            throw "Could not read releases for $Repository from GitHub. Log in with gh, set GITHUB_TOKEN, or pass -LatestManifest <path>. $($_.Exception.Message)"
        }
    }

    $bestRelease = $null
    $bestAsset = $null
    $bestDate = ''
    foreach ($release in $releases) {
        if ([bool](Get-Prop $release 'draft')) {
            continue
        }
        foreach ($asset in @(Get-Prop $release 'assets')) {
            if ([string](Get-Prop $asset 'name') -ne 'musething-dev-image-manifest.json') {
                continue
            }
            $created = [string](Get-Prop $release 'created_at')
            if ($null -eq $bestRelease -or [string]::CompareOrdinal($created, $bestDate) -gt 0) {
                $bestRelease = $release
                $bestAsset = $asset
                $bestDate = $created
            }
            break
        }
    }
    if ($null -eq $bestRelease -or $null -eq $bestAsset) {
        throw "No published dev release with musething-dev-image-manifest.json was found in $Repository. Build and publish one first, or pass -LatestManifest <path>."
    }

    $tag = [string](Get-Prop $bestRelease 'tag_name')
    $downloaded = $false
    if ($gh -and $source -eq 'gh' -and $tag) {
        $download = Invoke-Capture -FilePath $gh -Arguments @(
            'release', 'download', $tag,
            '--repo', $Repository,
            '--pattern', 'musething-dev-image-manifest.json',
            '--output', $Destination,
            '--clobber'
        )
        if ($download.ExitCode -eq 0 -and (Test-Path -LiteralPath $Destination -PathType Leaf)) {
            $downloaded = $true
        }
    }
    if (-not $downloaded) {
        $assetUrl = [string](Get-Prop $bestAsset 'browser_download_url')
        if (-not $assetUrl) {
            throw 'The latest dev release manifest has no download URL.'
        }
        Invoke-WebRequest -Uri $assetUrl -OutFile $Destination -Headers (Get-GitHubHeaders) -UseBasicParsing -TimeoutSec 60
    }
    if (-not (Test-Path -LiteralPath $Destination -PathType Leaf)) {
        throw 'Could not download the latest dev release manifest.'
    }
}

function Resolve-ManifestFile {
    param(
        [string]$RepoRoot,
        [string]$RequestedPath,
        [string]$Repository,
        [string]$TempRoot
    )

    if ($RequestedPath) {
        if (-not (Test-Path -LiteralPath $RequestedPath -PathType Leaf)) {
            throw "Manifest file not found: $RequestedPath"
        }
        return (Resolve-Path -LiteralPath $RequestedPath).Path
    }

    $existing = Join-Parts $RepoRoot @('docs', 'flasher', 'latest-dev.json')
    $tempManifest = Join-Path $TempRoot 'latest-dev.json'
    try {
        Get-LatestDevReleaseManifest -Repository $Repository -Destination $tempManifest
        return $tempManifest
    } catch {
        if (Test-Path -LiteralPath $existing -PathType Leaf) {
            Write-Warning "Could not fetch the latest release manifest from GitHub. Using the existing docs\flasher\latest-dev.json. $($_.Exception.Message)"
            return (Resolve-Path -LiteralPath $existing).Path
        }
        throw
    }
}

function Read-ManifestJson {
    param([string]$Path)
    $raw = Get-Content -LiteralPath $Path -Raw
    try {
        $data = $raw | ConvertFrom-Json
    } catch {
        throw "The latest release manifest is not valid JSON: $Path"
    }
    if ($null -eq $data) {
        throw "The latest release manifest is empty: $Path"
    }
    if ((Get-Prop $data 'schema') -ne 1) {
        throw 'The latest release manifest has an unsupported schema.'
    }
    if ([string](Get-Prop $data 'image') -ne 'dev') {
        throw 'The latest release manifest is not for a dev image.'
    }
    foreach ($field in @('tag', 'sha256', 'asset', 'assetUrl', 'releaseUrl', 'version', 'commit')) {
        if (-not [string](Get-Prop $data $field)) {
            throw "The latest release manifest is missing $field."
        }
    }
    if ([string](Get-Prop $data 'sha256') -notmatch '^[0-9a-fA-F]{64}$') {
        throw 'The latest release manifest has an invalid SHA-256 checksum.'
    }
    if ($null -eq $data.PSObject.Properties['hardwareVerified']) {
        throw 'The latest release manifest is missing hardwareVerified.'
    }
    return $data
}

function Get-LocalZipCandidates {
    param([string]$RepoRoot)
    $candidates = New-Object System.Collections.Generic.List[string]
    $zipName = 'musething-dev-image-superbird-flashthing.zip'
    $deploy = Join-Parts $RepoRoot @('build', 'tmp', 'deploy', 'images', 'superbird')
    $candidates.Add((Join-Path $deploy $zipName))
    $candidates.Add((Join-Path (Join-Path $RepoRoot 'release') $zipName))
    $homeDir = $env:USERPROFILE
    if (-not $homeDir) {
        $homeDir = $env:HOME
    }
    if ($homeDir) {
        $downloads = Join-Path $homeDir 'Downloads'
        $candidates.Add((Join-Path $downloads $zipName))
        $candidates.Add((Join-Parts $downloads @('musething', $zipName)))
    }
    $candidates.Add((Join-Path (Get-TestDownloadDir) $zipName))
    return $candidates
}

function Find-NewestLocalZip {
    param([string]$RepoRoot)
    $newest = $null
    foreach ($candidate in (Get-LocalZipCandidates -RepoRoot $RepoRoot)) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $item = Get-Item -LiteralPath $candidate
            if ($null -eq $newest -or $item.LastWriteTimeUtc -gt $newest.LastWriteTimeUtc) {
                $newest = $item
            }
        }
    }
    if ($null -eq $newest) {
        return $null
    }
    return $newest.FullName
}

function Get-LatestReleaseZip {
    param(
        $Manifest,
        [string]$Repository,
        [string]$TempRoot
    )

    $asset = [string](Get-Prop $Manifest 'asset')
    if (-not $asset) {
        throw 'The release manifest does not name a ZIP asset.'
    }
    $downloadDir = Get-TestDownloadDir
    New-Item -ItemType Directory -Force -Path $downloadDir | Out-Null
    $destination = Join-Path $downloadDir $asset
    $staging = Join-Path $TempRoot ('download-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force -Path $staging | Out-Null
    $staged = Join-Path $staging $asset

    Write-Host "Downloading the latest dev ZIP from release $([string](Get-Prop $Manifest 'tag'))..." -ForegroundColor Cyan
    $downloaded = $false
    $gh = Find-Gh
    $tag = [string](Get-Prop $Manifest 'tag')
    if ($gh -and $tag) {
        $result = Invoke-Capture -FilePath $gh -Arguments @(
            'release', 'download', $tag,
            '--repo', $Repository,
            '--pattern', $asset,
            '--dir', $staging,
            '--clobber'
        )
        if ($result.ExitCode -eq 0 -and (Test-Path -LiteralPath $staged -PathType Leaf)) {
            $downloaded = $true
        }
    }
    if (-not $downloaded) {
        $assetUrl = [string](Get-Prop $Manifest 'assetUrl')
        try {
            Invoke-WebRequest -Uri $assetUrl -OutFile $staged -Headers (Get-GitHubHeaders) -UseBasicParsing -TimeoutSec 3600
        } catch {
            throw "Could not download the latest dev ZIP. Download it from GitHub Releases and pass -ZipPath <path>. $($_.Exception.Message)"
        }
    }

    $actual = (Get-FileHash -LiteralPath $staged -Algorithm SHA256).Hash.ToLowerInvariant()
    $expected = ([string](Get-Prop $Manifest 'sha256')).ToLowerInvariant()
    if ($actual -ne $expected) {
        throw 'The downloaded dev ZIP SHA-256 does not match the latest release manifest.'
    }
    Move-Item -LiteralPath $staged -Destination $destination -Force
    return $destination
}

function Resolve-ImageZip {
    param(
        [string]$RequestedPath,
        [string]$RepoRoot,
        $Manifest,
        [string]$Repository,
        [string]$TempRoot
    )

    if ($RequestedPath) {
        if (-not (Test-Path -LiteralPath $RequestedPath -PathType Leaf)) {
            throw "Image ZIP not found: $RequestedPath"
        }
        return (Resolve-Path -LiteralPath $RequestedPath).Path
    }
    $local = Find-NewestLocalZip -RepoRoot $RepoRoot
    if ($local) {
        Write-Host "Using image ZIP: $local"
        return $local
    }
    if ($NoDownload) {
        throw 'No local dev image ZIP was found. Download one from GitHub Releases and pass -ZipPath <path>, or omit -NoDownload.'
    }
    $downloaded = Get-LatestReleaseZip -Manifest $Manifest -Repository $Repository -TempRoot $TempRoot
    Write-Host "Downloaded image ZIP: $downloaded"
    return $downloaded
}

function Get-ChecksumLine {
    param(
        [string]$ResolvedZipPath,
        [string]$ZipHash
    )

    $adjacent = "$ResolvedZipPath.sha256"
    if (Test-Path -LiteralPath $adjacent -PathType Leaf) {
        $raw = Get-Content -LiteralPath $adjacent -Raw
        if ($raw -and $raw -match '(?i)\b([0-9a-f]{64})\b') {
            $expected = $Matches[1].ToLowerInvariant()
            if ($expected -ne $ZipHash) {
                throw "The image ZIP SHA-256 does not match $adjacent. Download or build the file again."
            }
            return [pscustomobject]@{
                Line   = "$ZipHash  $(Split-Path -Leaf $ResolvedZipPath)"
                Source = $adjacent
            }
        }
    }
    return [pscustomobject]@{
        Line   = "$ZipHash  $(Split-Path -Leaf $ResolvedZipPath)"
        Source = 'the computed file hash'
    }
}

function Read-SdkToken {
    param([string]$Path)

    if ($Path) {
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
            throw "Token file not found: $Path"
        }
        $resolved = (Resolve-Path -LiteralPath $Path).Path
        $candidate = ([System.IO.File]::ReadAllText($resolved)).Trim()
        if ($candidate -cnotmatch $script:TokenPattern) {
            throw "The token file does not contain a valid Muse SDK token. It must start with mgst_ and have 48 characters."
        }
        $script:Secrets += $candidate
        return $candidate
    }

    for ($attempt = 0; $attempt -lt 3; $attempt += 1) {
        $secure = Read-Host -AsSecureString -Prompt 'Paste the Muse SDK token (hidden; it starts with mgst_)'
        $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try {
            $candidate = ([System.Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)).Trim()
        } finally {
            [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
        if ($candidate -cmatch $script:TokenPattern) {
            $script:Secrets += $candidate
            return $candidate
        }
        Write-Host 'That token format is not valid. It must start with mgst_ and have 48 characters.' -ForegroundColor Yellow
    }
    throw 'No valid Muse SDK token was entered.'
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
            Write-Warning 'Could not run Get-PnpDevice. Continuing without the USB device check.'
        } else {
            Write-Warning 'USB device check is only available on Windows. Continuing without it.'
        }
        return $true
    }
    if ($status.Count -gt 0) {
        Write-Host '  Car Thing found in maskrom mode (1b8e:c003).' -ForegroundColor Green
        return $true
    }

    Write-Host ''
    Write-Host 'Put the Car Thing in maskrom mode now:' -ForegroundColor Yellow
    Write-Host '  1. Unplug the Car Thing from USB.'
    Write-Host '  2. Hold presets 1 and 4 together.'
    Write-Host '  3. Plug the USB-C data cable into this laptop.'
    Write-Host '  4. Release the buttons when Windows sees 1b8e:c003.'
    if ($Seconds -le 0) {
        return $false
    }
    Write-Host "Waiting up to $Seconds seconds for the Car Thing..."
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        $status = Get-MaskromStatus
        if ($status.Supported -and $status.Count -gt 0) {
            Write-Host '  Car Thing found in maskrom mode (1b8e:c003).' -ForegroundColor Green
            return $true
        }
    }
    return $false
}

function Find-Browser {
    param([string]$RequestedPath)

    if ($RequestedPath) {
        if (-not (Test-Path -LiteralPath $RequestedPath -PathType Leaf)) {
            throw "Browser not found: $RequestedPath"
        }
        return (Resolve-Path -LiteralPath $RequestedPath).Path
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    if (${env:ProgramFiles}) {
        $candidates.Add((Join-Parts ${env:ProgramFiles} @('Google', 'Chrome', 'Application', 'chrome.exe')))
        $candidates.Add((Join-Parts ${env:ProgramFiles} @('Microsoft', 'Edge', 'Application', 'msedge.exe')))
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates.Add((Join-Parts ${env:ProgramFiles(x86)} @('Google', 'Chrome', 'Application', 'chrome.exe')))
        $candidates.Add((Join-Parts ${env:ProgramFiles(x86)} @('Microsoft', 'Edge', 'Application', 'msedge.exe')))
    }
    if ($env:LOCALAPPDATA) {
        $candidates.Add((Join-Parts $env:LOCALAPPDATA @('Google', 'Chrome', 'Application', 'chrome.exe')))
    }
    foreach ($name in @('chrome.exe', 'msedge.exe', 'chrome', 'msedge')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) {
            $candidates.Add($command.Source)
        }
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw 'Chrome or Edge was not found. Install desktop Chrome or Edge, or pass -BrowserPath <path>.'
}

function Start-FlasherServer {
    param(
        [string]$RepoRoot,
        [int]$PortNumber,
        [string]$LogDir
    )

    $serverScript = Join-Parts $RepoRoot @('scripts', 'start-flasher.ps1')
    if (-not (Test-Path -LiteralPath $serverScript -PathType Leaf)) {
        throw "The flasher launcher was not found at $serverScript."
    }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $outLog = Join-Path $LogDir 'server.out.log'
    $errLog = Join-Path $LogDir 'server.err.log'
    $hostExe = Get-HostExe
    $arguments = @(
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-File', ('"' + $serverScript + '"'),
        '-Port', "$PortNumber",
        '-Server', 'powershell',
        '-NoOpen'
    )
    $startParams = @{
        FilePath               = $hostExe
        ArgumentList           = $arguments
        PassThru               = $true
        RedirectStandardOutput = $outLog
        RedirectStandardError  = $errLog
    }
    if ($env:OS -eq 'Windows_NT') {
        $startParams['WindowStyle'] = 'Hidden'
    }
    $process = Start-Process @startParams
    $url = "http://127.0.0.1:$PortNumber/flasher/"
    for ($attempt = 0; $attempt -lt 60; $attempt += 1) {
        if ($process.HasExited) {
            $details = ''
            if (Test-Path -LiteralPath $errLog) {
                $details = (Get-Content -LiteralPath $errLog -Raw).Trim()
            }
            if (-not $details -and (Test-Path -LiteralPath $outLog)) {
                $details = (Get-Content -LiteralPath $outLog -Raw).Trim()
            }
            throw "The flasher server exited with code $($process.ExitCode). $details"
        }
        if ((Test-HttpReady -Url $url) -and (Test-HttpReady -Url ($url + 'latest-dev.json'))) {
            return $process
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
    throw "The local flasher server did not start on port $PortNumber."
}

function Wait-BrowserTarget {
    param(
        [int]$DebugPort,
        [int]$TimeoutSeconds,
        $BrowserProcess
    )

    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($BrowserProcess -and $BrowserProcess.HasExited) {
            throw 'Chrome or Edge exited before the flasher page opened.'
        }
        try {
            $response = Invoke-WebRequest -Uri "http://127.0.0.1:$DebugPort/json/list" -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            $targets = @($response.Content | ConvertFrom-Json)
            $fallback = $null
            foreach ($target in $targets) {
                if ((Get-Prop $target 'type') -ne 'page') {
                    continue
                }
                $wsUrl = [string](Get-Prop $target 'webSocketDebuggerUrl')
                if (-not $wsUrl) {
                    continue
                }
                if ($null -eq $fallback) {
                    $fallback = $target
                }
                $targetUrl = [string](Get-Prop $target 'url')
                if ($targetUrl -like '*/flasher/*') {
                    return $target
                }
            }
            if ($fallback) {
                return $fallback
            }
        } catch {
            # The debug port is not ready yet.
        }
        Start-Sleep -Milliseconds 250
    }
    throw 'Timed out waiting for the Chrome or Edge debugging port.'
}

function Connect-Cdp {
    param([string]$WebSocketUrl)

    $socket = New-Object System.Net.WebSockets.ClientWebSocket
    $cts = New-Object System.Threading.CancellationTokenSource
    try {
        [void]$socket.ConnectAsync([Uri]$WebSocketUrl, $cts.Token).GetAwaiter().GetResult()
    } catch {
        $socket.Dispose()
        $cts.Dispose()
        throw "Could not connect to the browser debug port: $($_.Exception.Message)"
    }
    $script:CdpState = @{
        Socket = $socket
        NextId = 1
        Cts    = $cts
        Buffer = New-Object byte[] 65536
    }
}

function Send-CdpText {
    param([string]$Text)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
    $segment = [System.ArraySegment[byte]]::new($bytes)
    [void]$script:CdpState.Socket.SendAsync(
        $segment,
        [System.Net.WebSockets.WebSocketMessageType]::Text,
        $true,
        $script:CdpState.Cts.Token
    ).GetAwaiter().GetResult()
}

function Receive-CdpText {
    $stream = New-Object System.IO.MemoryStream
    try {
        while ($true) {
            $buffer = $script:CdpState.Buffer
            $segment = [System.ArraySegment[byte]]::new($buffer, 0, $buffer.Length)
            $result = $script:CdpState.Socket.ReceiveAsync($segment, $script:CdpState.Cts.Token).GetAwaiter().GetResult()
            if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) {
                throw 'The browser debugging connection closed.'
            }
            if ($result.Count -gt 0) {
                $stream.Write($buffer, 0, $result.Count)
            }
            if ($result.EndOfMessage) {
                break
            }
        }
        return [System.Text.Encoding]::UTF8.GetString($stream.ToArray())
    } finally {
        $stream.Dispose()
    }
}

function Invoke-Cdp {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Method,
        [hashtable]$Params = @{}
    )

    if ($null -eq $script:CdpState) {
        throw 'Browser debugging is not connected.'
    }
    $id = $script:CdpState.NextId
    $script:CdpState.NextId += 1
    $request = @{ id = $id; method = $Method; params = $Params }
    $json = ConvertTo-Json -InputObject $request -Depth 20 -Compress
    Send-CdpText -Text $json
    while ($true) {
        $raw = Receive-CdpText
        $message = $raw | ConvertFrom-Json
        $messageId = Get-Prop $message 'id'
        if ($null -ne $messageId -and [int]$messageId -eq $id) {
            $errorObject = Get-Prop $message 'error'
            if ($errorObject) {
                $errorMessage = [string](Get-Prop $errorObject 'message')
                throw "Browser command $Method failed: $errorMessage"
            }
            return (Get-Prop $message 'result')
        }
    }
}

function Invoke-Js {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Expression,
        [switch]$UserGesture
    )

    $params = @{ expression = $Expression; returnByValue = $true; awaitPromise = $true }
    if ($UserGesture) {
        $params['userGesture'] = $true
    }
    $result = Invoke-Cdp -Method 'Runtime.evaluate' -Params $params
    $details = Get-Prop $result 'exceptionDetails'
    if ($details) {
        $description = ''
        $exception = Get-Prop $details 'exception'
        if ($exception) {
            $description = [string](Get-Prop $exception 'description')
        }
        if (-not $description) {
            $description = [string](Get-Prop $details 'text')
        }
        throw ('Browser script failed: ' + (Protect-Text $description))
    }
    $valueHolder = Get-Prop $result 'result'
    if ($valueHolder) {
        return (Get-Prop $valueHolder 'value')
    }
    return $null
}

function Wait-JsTrue {
    param(
        [string]$Expression,
        [string]$Description,
        [int]$TimeoutSeconds = 30,
        [switch]$RetryErrors
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ($true) {
        try {
            $value = Invoke-Js -Expression $Expression
        } catch {
            if (-not $RetryErrors -or (Get-Date) -ge $deadline) {
                throw
            }
            Start-Sleep -Milliseconds 250
            continue
        }
        if ($value -eq $true) {
            return
        }
        if ((Get-Date) -ge $deadline) {
            throw "Timed out waiting for $Description."
        }
        Start-Sleep -Milliseconds 250
    }
}

function Invoke-JsClick {
    param([string]$ElementId)
    $safeId = $ElementId -replace "'", ''
    $expression = "(function(){const el=document.getElementById('$safeId');if(!el){return false;}el.click();return true;})()"
    $clicked = Invoke-Js -Expression $expression
    if ($clicked -ne $true) {
        throw "Could not find the $safeId control on the flasher page."
    }
}

function Invoke-RealClick {
    param([string]$ElementId)
    $safeId = $ElementId -replace "'", ''
    $expression = @"
(function(){
  const el = document.getElementById('$safeId');
  if (!el) return null;
  el.scrollIntoView({ block: 'center', inline: 'center' });
  const rect = el.getBoundingClientRect();
  return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, width: rect.width, height: rect.height };
})()
"@
    $position = Invoke-Js -Expression $expression
    if ($null -eq $position) {
        throw "Could not find the $safeId control on the flasher page."
    }
    $width = [double](Get-Prop $position 'width')
    $height = [double](Get-Prop $position 'height')
    if ($width -le 0 -or $height -le 0) {
        throw "The $safeId control is not visible."
    }
    $x = [double](Get-Prop $position 'x')
    $y = [double](Get-Prop $position 'y')
    Start-Sleep -Milliseconds 150
    Invoke-Cdp -Method 'Input.dispatchMouseEvent' -Params @{
        type = 'mousePressed'; x = $x; y = $y; button = 'left'; clickCount = 1
    } | Out-Null
    Start-Sleep -Milliseconds 50
    Invoke-Cdp -Method 'Input.dispatchMouseEvent' -Params @{
        type = 'mouseReleased'; x = $x; y = $y; button = 'left'; clickCount = 1
    } | Out-Null
}

function Set-JsInputValue {
    param(
        [string]$ElementId,
        [string]$Value
    )
    $safeId = $ElementId -replace "'", ''
    $quoted = ConvertTo-Json -InputObject $Value -Compress
    $expression = @"
(function(){
  const el = document.getElementById('$safeId');
  if (!el) return false;
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  setter.call(el, $quoted);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  return true;
})()
"@
    $changed = Invoke-Js -Expression $expression
    if ($changed -ne $true) {
        throw "Could not set the $safeId field."
    }
}

function Get-FlasherUi {
    $expression = @'
(function () {
  function el(id) { return document.getElementById(id); }
  function text(id) { const node = el(id); return node ? node.textContent.trim() : ''; }
  function visible(id) { const node = el(id); return !!node && !node.hidden; }
  const expected = el('expected-sha256');
  const start = el('start-btn');
  const token = el('token-input');
  const reveal = el('token-reveal');
  const verify = el('verify-box');
  return {
    ready: text('support-text'),
    latestVisible: visible('latest-card'),
    latestTag: text('latest-tag'),
    latestMeta: text('latest-meta'),
    latestStatus: text('latest-status'),
    latestChecksum: text('latest-checksum'),
    latestDownload: el('latest-download') ? el('latest-download').href : '',
    latestRelease: el('latest-release') ? el('latest-release').href : '',
    detailsVisible: visible('image-details'),
    fileError: visible('file-error') ? text('file-error') : '',
    fileSub: text('file-sub'),
    dropTitle: text('file-title'),
    metaSha: text('meta-sha256'),
    metaSteps: text('meta-steps'),
    checksumState: text('meta-checksum-state'),
    checksumNoteVisible: visible('checksum-note'),
    checksumNote: text('checksum-note'),
    expectedValue: expected ? expected.value : '',
    expectedInvalid: !!expected && expected.getAttribute('aria-invalid') === 'true',
    startDisabled: !!start && start.disabled,
    status: text('status-text'),
    tokenType: token ? token.type : '',
    tokenEmpty: !token || token.value === '',
    tokenNoteVisible: visible('token-note'),
    tokenNote: text('token-note'),
    tokenErrorVisible: visible('token-error'),
    tokenError: text('token-error'),
    revealText: text('token-reveal'),
    revealPressed: reveal ? reveal.getAttribute('aria-pressed') : '',
    verifyOpen: !!verify && verify.open
  };
})()
'@
    return Invoke-Js -Expression $expression
}

function Get-FlashRunState {
    $expression = @'
(function () {
  function text(id) { const node = document.getElementById(id); return node ? node.textContent.trim() : ''; }
  function visible(id) { const node = document.getElementById(id); return !!node && !node.hidden; }
  return {
    gestureVisible: visible('gesture-panel'),
    gestureTitle: text('gesture-title'),
    gestureButton: text('gesture-btn'),
    progressVisible: visible('progress-panel'),
    stage: text('stage-text'),
    percent: text('progress-percent'),
    progressStep: text('progress-step'),
    status: text('status-text'),
    doneVisible: visible('done-panel'),
    errorVisible: visible('error-panel'),
    errorText: text('run-error-text')
  };
})()
'@
    return Invoke-Js -Expression $expression
}

function Get-FinalState {
    $expression = @'
(function () {
  function el(id) { return document.getElementById(id); }
  function text(id) { const node = el(id); return node ? node.textContent.trim() : ''; }
  function visible(id) { const node = el(id); return !!node && !node.hidden; }
  const entries = Array.from(document.querySelectorAll('#log-list li')).map(function (item) { return item.textContent.trim(); });
  const token = el('token-input');
  return {
    doneVisible: visible('done-panel'),
    errorVisible: visible('error-panel'),
    tokenNoteVisible: visible('done-token-note'),
    tokenNote: text('done-token-note'),
    tokenCleared: !token || token.value === '',
    progressStep: text('progress-step'),
    logText: entries.join('\n')
  };
})()
'@
    return Invoke-Js -Expression $expression
}

function Invoke-Prechecks {
    param(
        [string]$ResolvedZipPath,
        [string]$ZipHash,
        [string]$ChecksumLine,
        $Manifest,
        [string]$Token
    )

    Write-Step 'Checking the browser flasher page'
    Wait-JsTrue -Expression "document.readyState === 'complete' && !!document.getElementById('support-text')" -Description 'the flasher page' -TimeoutSeconds 30 -RetryErrors

    $deadline = (Get-Date).AddSeconds(30)
    while ($true) {
        $ui = Get-FlasherUi
        if ($ui.ready -eq 'WebUSB ready') {
            break
        }
        if ($ui.ready -eq 'WebUSB unavailable') {
            throw 'The page reports WebUSB unavailable. Use desktop Chrome or Edge on localhost.'
        }
        if ((Get-Date) -ge $deadline) {
            throw "Timed out waiting for WebUSB ready. The status is: $($ui.ready)"
        }
        Start-Sleep -Milliseconds 250
    }
    Write-Check 'WebUSB ready.'

    Wait-JsTrue -Expression "!document.getElementById('latest-card').hidden" -Description 'the latest-release card' -TimeoutSeconds 20
    $ui = Get-FlasherUi
    $manifestTag = [string](Get-Prop $Manifest 'tag')
    $manifestSha = ([string](Get-Prop $Manifest 'sha256')).ToLowerInvariant()
    $manifestVersion = [string](Get-Prop $Manifest 'version')
    $manifestCommit = [string](Get-Prop $Manifest 'commit')
    $manifestDownload = [string](Get-Prop $Manifest 'assetUrl')
    $manifestRelease = [string](Get-Prop $Manifest 'releaseUrl')
    if ([bool](Get-Prop $Manifest 'hardwareVerified')) {
        $expectedStatus = 'Hardware verified'
    } else {
        $expectedStatus = 'Not verified on hardware'
    }

    Assert-Check $ui.latestVisible 'The latest-release card is hidden.'
    Assert-Check ($ui.latestTag -eq $manifestTag) "The latest-release card shows tag '$($ui.latestTag)' instead of '$manifestTag'."
    Assert-Check ($ui.latestChecksum.ToLowerInvariant() -eq $manifestSha) 'The latest-release card shows a different SHA-256 checksum.'
    Assert-Check ($ui.latestStatus -eq $expectedStatus) "The latest-release card shows status '$($ui.latestStatus)' instead of '$expectedStatus'."
    Assert-Check ($ui.latestDownload -eq $manifestDownload) 'The latest-release Download ZIP link is wrong.'
    Assert-Check ($ui.latestRelease -eq $manifestRelease) 'The latest-release notes link is wrong.'
    $metaParts = @($ui.latestMeta -split ' \u00b7 ')
    Assert-Check ($metaParts.Count -eq 3) "The latest-release card did not show version, commit, and size: $($ui.latestMeta)"
    Assert-Check ($metaParts[0] -eq ('v' + $manifestVersion)) "The latest-release card version is '$($metaParts[0])' instead of 'v$manifestVersion'."
    if ($manifestCommit.Length -ge 8) {
        Assert-Check ($metaParts[1] -eq $manifestCommit.Substring(0, 8).ToLowerInvariant()) "The latest-release card commit is '$($metaParts[1])'."
    }
    Assert-Check ($metaParts[2].Trim() -ne '') 'The latest-release card did not show a size.'
    Write-Check "Latest-release card shows $manifestTag, version, commit, size, status, and checksum."

    Invoke-JsClick -ElementId 'use-latest-checksum'
    $ui = Get-FlasherUi
    Assert-Check ($ui.expectedValue.ToLowerInvariant() -eq $manifestSha) 'Use this checksum did not fill the Expected SHA-256 field.'
    Assert-Check $ui.verifyOpen 'Use this checksum did not open the verification box.'
    Write-Check 'Use this checksum fills the Expected SHA-256 field.'

    Write-Host '  Selecting the image ZIP in the page...'
    $document = Invoke-Cdp -Method 'DOM.getDocument' -Params @{ depth = 1 }
    $root = Get-Prop $document 'root'
    $rootId = Get-Prop $root 'nodeId'
    Assert-Check ($null -ne $rootId) 'Could not read the page document through the browser debug port.'
    $query = Invoke-Cdp -Method 'DOM.querySelector' -Params @{ nodeId = [int]$rootId; selector = '#image-file' }
    $nodeId = Get-Prop $query 'nodeId'
    if (-not $nodeId) {
        throw 'Could not find the image file input on the flasher page.'
    }
    Invoke-Cdp -Method 'DOM.setFileInputFiles' -Params @{ nodeId = [int]$nodeId; files = [string[]]@($ResolvedZipPath) } | Out-Null

    $deadline = (Get-Date).AddSeconds(180)
    $dispatchAt = (Get-Date).AddSeconds(1)
    $changeDispatched = $false
    $ui = $null
    while ($true) {
        $ui = Get-FlasherUi
        if ($ui.fileError) {
            throw "The flasher rejected the ZIP: $($ui.fileError)"
        }
        if ($ui.detailsVisible) {
            break
        }
        if (-not $changeDispatched -and (Get-Date) -ge $dispatchAt) {
            $changeDispatched = $true
            if ($ui.dropTitle -eq 'Select image ZIP') {
                Invoke-Js -Expression "document.getElementById('image-file').dispatchEvent(new Event('change', { bubbles: true })); true" | Out-Null
            }
        }
        if ((Get-Date) -ge $deadline) {
            throw "Timed out waiting for the flasher to read $ResolvedZipPath."
        }
        Start-Sleep -Milliseconds 250
    }
    Assert-Check ($ui.metaSha.ToLowerInvariant() -eq $ZipHash) 'The page SHA-256 does not match the selected ZIP file.'
    $baseSteps = 0
    try {
        $baseSteps = [int]$ui.metaSteps
    } catch {
        $baseSteps = 0
    }
    Assert-Check ($baseSteps -ge 1) "Could not read the image step count: $($ui.metaSteps)"
    Write-Check "Page read the ZIP: $baseSteps steps, SHA-256 matches the local file."

    Set-JsInputValue -ElementId 'expected-sha256' -Value $ChecksumLine
    Start-Sleep -Milliseconds 100
    $ui = Get-FlasherUi
    Assert-Check (-not $ui.expectedInvalid) "The flasher rejected the expected checksum: $($ui.checksumNote)"
    Assert-Check ($ui.checksumState -eq 'Matches expected checksum') "Expected checksum match, but the page shows '$($ui.checksumState)'."
    Assert-Check (-not $ui.startDisabled) 'Flash Car Thing stayed disabled after a matching checksum.'
    Assert-Check ($ui.checksumNote -match 'Checksum matches') 'The page did not show the checksum match note.'
    Write-Check 'Matching checksum shows the match note and enables Flash Car Thing.'

    $firstChar = $ZipHash.Substring(0, 1)
    if ($firstChar -eq '0') {
        $badFirstChar = '1'
    } else {
        $badFirstChar = '0'
    }
    $badHash = $badFirstChar + $ZipHash.Substring(1)
    Set-JsInputValue -ElementId 'expected-sha256' -Value $badHash
    Start-Sleep -Milliseconds 100
    $ui = Get-FlasherUi
    Assert-Check ($ui.checksumState -eq 'Does not match') "A bad checksum should show Does not match, but the page shows '$($ui.checksumState)'."
    Assert-Check $ui.startDisabled 'Flash Car Thing stayed enabled after a checksum mismatch.'
    Assert-Check ($ui.checksumNote -match 'does not match') 'The page did not show the checksum mismatch note.'
    Write-Check 'Checksum mismatch disables Flash Car Thing.'

    Set-JsInputValue -ElementId 'expected-sha256' -Value 'not-a-checksum'
    Start-Sleep -Milliseconds 100
    $ui = Get-FlasherUi
    Assert-Check ($ui.checksumState -eq 'Invalid expected checksum') "An invalid checksum should show Invalid expected checksum, but the page shows '$($ui.checksumState)'."
    Assert-Check $ui.expectedInvalid 'The checksum field is not marked invalid.'
    Assert-Check $ui.startDisabled 'Flash Car Thing stayed enabled after an invalid checksum.'
    Write-Check 'Invalid checksum disables Flash Car Thing.'

    Set-JsInputValue -ElementId 'expected-sha256' -Value $ChecksumLine
    Start-Sleep -Milliseconds 100
    $ui = Get-FlasherUi
    Assert-Check ($ui.checksumState -eq 'Matches expected checksum') 'The correct checksum did not match again after the block tests.'
    Assert-Check (-not $ui.startDisabled) 'Flash Car Thing did not turn on again after restoring the correct checksum.'

    Invoke-JsClick -ElementId 'use-latest-checksum'
    $ui = Get-FlasherUi
    Assert-Check ($ui.expectedValue.ToLowerInvariant() -eq $manifestSha) 'Use this checksum did not use the latest release checksum.'
    $latestZipMatches = ($manifestSha -eq $ZipHash)
    if ($latestZipMatches) {
        Assert-Check ($ui.checksumState -eq 'Matches expected checksum') 'The latest checksum should match the downloaded ZIP.'
        Assert-Check (-not $ui.startDisabled) 'Flash Car Thing should be enabled when the latest checksum matches.'
        Write-Check 'Latest release checksum matches the selected ZIP and enables the flash.'
    } else {
        Assert-Check ($ui.checksumState -eq 'Does not match') 'The latest checksum should not match a different local ZIP.'
        Assert-Check $ui.startDisabled 'Flash Car Thing stayed enabled when the latest checksum did not match the ZIP.'
        Write-Check 'Latest release checksum blocks a different local ZIP.'
    }

    Set-JsInputValue -ElementId 'expected-sha256' -Value $ChecksumLine
    Start-Sleep -Milliseconds 100
    $ui = Get-FlasherUi
    Assert-Check ($ui.checksumState -eq 'Matches expected checksum') 'The selected ZIP checksum did not match before the token check.'
    Assert-Check (-not $ui.startDisabled) 'Flash Car Thing is disabled before the token check.'

    Set-JsInputValue -ElementId 'token-input' -Value $Token
    Start-Sleep -Milliseconds 150
    $ui = Get-FlasherUi
    Assert-Check ($ui.tokenType -eq 'password') 'The token field does not mask the token.'
    Assert-Check (-not $ui.tokenEmpty) 'The token field did not receive the token.'
    Assert-Check (-not $ui.tokenErrorVisible) "The token field rejected the token: $($ui.tokenError)"
    Assert-Check $ui.tokenNoteVisible 'The token field did not show a validation note.'
    Assert-Check ($ui.tokenNote -like 'Token looks valid*') "The token note is unexpected: $($ui.tokenNote)"
    Write-Check 'Token field masks a valid token and shows the first-boot note.'

    Invoke-JsClick -ElementId 'token-reveal'
    $ui = Get-FlasherUi
    Assert-Check ($ui.tokenType -eq 'text') 'Show did not reveal the token.'
    Assert-Check ($ui.revealText -eq 'Hide') 'Show did not change the button to Hide.'
    Assert-Check ($ui.revealPressed -eq 'true') 'Show did not update the pressed state.'
    Invoke-JsClick -ElementId 'token-reveal'
    $ui = Get-FlasherUi
    Assert-Check ($ui.tokenType -eq 'password') 'Hide did not mask the token again.'
    Assert-Check ($ui.revealText -eq 'Show') 'Hide did not change the button back to Show.'
    Assert-Check ($ui.revealPressed -eq 'false') 'Hide did not clear the pressed state.'
    Assert-Check (-not $ui.startDisabled) 'Flash Car Thing is disabled after the token check.'
    Write-Check 'Show and Hide work, and Flash Car Thing is enabled.'

    return [pscustomobject]@{
        BaseSteps        = $baseSteps
        LatestZipMatches = $latestZipMatches
        LatestTag        = $manifestTag
    }
}

function Invoke-BrowserFlash {
    param(
        [int]$BaseSteps,
        [string]$Token,
        [int]$WaitSeconds
    )

    Write-Step 'Starting the flash'
    $ui = Get-FlasherUi
    Assert-Check (-not $ui.startDisabled) 'Flash Car Thing is disabled.'
    Assert-Check ($ui.tokenType -eq 'password' -and -not $ui.tokenEmpty) 'The token field is not ready.'
    Invoke-JsClick -ElementId 'start-btn'

    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    $initialClicked = $false
    $reconnectClicked = $false
    $lastLine = ''
    $done = $false
    while ((Get-Date) -lt $deadline) {
        $state = Get-FlashRunState
        if ($state.errorVisible) {
            $detail = Invoke-Js -Expression @'
(function () {
  const items = Array.from(document.querySelectorAll('#log-list li')).slice(-8).map(function (item) { return item.textContent.trim(); });
  return document.getElementById('run-error-text').textContent.trim() + ' | Log: ' + items.join(' | ');
})()
'@
            throw ('Flash stopped: ' + $state.errorText + ' ' + (Protect-Text ([string]$detail)))
        }
        if ($state.doneVisible) {
            $done = $true
            break
        }
        if ($state.gestureVisible) {
            $isReconnect = ($state.gestureTitle -match 'Reconnect' -or $state.gestureButton -match 'Reconnect')
            if ($isReconnect) {
                if (-not $reconnectClicked) {
                    $reconnectClicked = $true
                    Write-Host '  Browser USB dialog: choose the Amlogic device (1b8e:c003) and click Connect.' -ForegroundColor Yellow
                    Invoke-RealClick -ElementId 'gesture-btn'
                    Start-Sleep -Milliseconds 300
                }
            } elseif (-not $initialClicked) {
                $initialClicked = $true
                Write-Host '  Browser USB dialog: choose GX-CHIP (1b8e:c003) and click Connect.' -ForegroundColor Yellow
                Invoke-RealClick -ElementId 'gesture-btn'
                Start-Sleep -Milliseconds 300
            }
        }
        if ($state.progressVisible) {
            $line = ('  ' + $state.stage + ' ' + $state.percent + ' ' + $state.progressStep).TrimEnd()
            if ($line -ne $lastLine) {
                Write-Host $line
                $lastLine = $line
            }
        } elseif ($state.status -and -not $state.gestureVisible) {
            $line = '  ' + $state.status
            if ($line -ne $lastLine) {
                Write-Host $line
                $lastLine = $line
            }
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $done) {
        throw "The flash did not finish within $WaitSeconds seconds."
    }

    $final = Get-FinalState
    Assert-Check $final.doneVisible 'The page did not show Flash complete.'
    Assert-Check (-not $final.errorVisible) 'The page shows an error after Flash complete.'
    Assert-Check $final.tokenNoteVisible 'The token completion note is hidden.'
    Assert-Check ($final.tokenNote -match 'Muse SDK token is included') "The completion note is unexpected: $($final.tokenNote)"
    Assert-Check $final.tokenCleared 'The token field did not clear after Flash complete.'
    $expectedTotal = $BaseSteps + 1
    $match = [regex]::Match($final.progressStep, '^(\d+) of (\d+) steps?$')
    Assert-Check $match.Success "Could not read the final step count: $($final.progressStep)"
    $doneSteps = [int]$match.Groups[1].Value
    $totalSteps = [int]$match.Groups[2].Value
    Assert-Check ($totalSteps -eq $expectedTotal -and $doneSteps -eq $expectedTotal) "Expected $expectedTotal steps with the token, but the page showed '$($final.progressStep)'."
    Assert-Check (-not $final.logText.Contains($Token)) 'The activity log contained the SDK token.'
    Write-Check "Flash complete at $($final.progressStep) (base $BaseSteps + 1 token step)."
    Write-Check 'The token field cleared and the completion note says the token is included.'
}

function Test-TcpPort {
    param(
        [string]$ComputerName,
        [int]$PortNumber,
        [int]$TimeoutMs = 1000
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $result = $client.BeginConnect($ComputerName, $PortNumber, $null, $null)
        if (-not $result.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            return $false
        }
        $client.EndConnect($result)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-CandidateSshHosts {
    param([string]$PreferredHost)
    $hosts = New-Object System.Collections.Generic.List[string]
    $hosts.Add($PreferredHost)
    if ($env:OS -eq 'Windows_NT' -and (Get-Command Get-NetAdapter -ErrorAction SilentlyContinue) -and (Get-Command Get-NetIPAddress -ErrorAction SilentlyContinue)) {
        try {
            $adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object {
                $_.Status -eq 'Up' -and (
                    $_.InterfaceDescription -match 'RNDIS|NCM|CDC|USB Ethernet|Remote NDIS|Gadget' -or
                    $_.Name -match 'RNDIS|NCM|CDC|USB Ethernet|Remote NDIS|Gadget'
                )
            })
            foreach ($adapter in $adapters) {
                $addresses = @(Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {
                    $_.IPAddress -ne '127.0.0.1' -and $_.IPAddress -notlike '169.254.*'
                })
                foreach ($address in $addresses) {
                    if (-not $hosts.Contains($address.IPAddress)) {
                        $hosts.Add($address.IPAddress)
                    }
                }
            }
        } catch {
            # Only the preferred host is available.
        }
    }
    return $hosts
}

function Wait-ForSshHost {
    param(
        [string]$PreferredHost,
        [int]$Seconds
    )

    $deadline = (Get-Date).AddSeconds($Seconds)
    $lastNote = Get-Date
    Write-Host "Waiting for SSH at $PreferredHost..."
    while ($true) {
        foreach ($candidateHost in (Get-CandidateSshHosts -PreferredHost $PreferredHost)) {
            if (Test-TcpPort -ComputerName $candidateHost -PortNumber 22 -TimeoutMs 1000) {
                return $candidateHost
            }
        }
        if ((Get-Date) -ge $deadline) {
            throw "The Car Thing did not answer SSH at $PreferredHost within $Seconds seconds. Check the Windows USB network adapter, or rerun with -DeviceHost <ip>."
        }
        if (((Get-Date) - $lastNote).TotalSeconds -ge 15) {
            Write-Host '  Still waiting for the Car Thing to answer SSH...'
            $lastNote = Get-Date
        }
        Start-Sleep -Seconds 2
    }
}

function Invoke-DeviceChecks {
    param(
        [string]$SshPath,
        [string]$ComputerName,
        [string]$TempDir,
        [string]$Token
    )

    $remoteScript = @'
echo MUSETHING_SETUP_BEGIN
musething-setup --show
setup_rc=$?
echo MUSETHING_SETUP_RC=$setup_rc
echo MUSETHING_IMPORT_BEGIN
systemctl status musething-import-token --no-pager -l 2>&1
systemctl show musething-import-token -p LoadState -p ActiveState -p SubState -p Result -p ExecMainStatus -p ExecMainStartTimestamp -p ExecMainExitTimestamp 2>&1
echo MUSETHING_ENV_BEGIN
env_dev=/dev/disk/by-partlabel/env
if [ -b "$env_dev" ]; then
  sectors=0
  env_path=$(readlink -f "$env_dev" 2>/dev/null || true)
  if [ -n "$env_path" ]; then
    env_name=$(basename "$env_path")
    sectors=$(cat "/sys/class/block/$env_name/size" 2>/dev/null || echo 0)
  fi
  case "$sectors" in ''|*[!0-9]*) sectors=0 ;; esac
  if [ "$sectors" -ge 8 ]; then
    nonzero=$(dd if="$env_dev" bs=512 skip=$((sectors - 8)) count=8 2>/dev/null | tr -d '\000' | wc -c | tr -d ' ')
    if [ "$nonzero" = "0" ]; then
      echo MUSETHING_ENV_TAIL_ZERO=1
    else
      echo MUSETHING_ENV_TAIL_ZERO=0
    fi
  else
    echo MUSETHING_ENV_TAIL_ZERO=unknown
  fi
else
  echo MUSETHING_ENV_TAIL_ZERO=missing
fi
echo MUSETHING_CHECK_END
'@
    $encoded = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($remoteScript))
    $remoteCommand = "echo $encoded | base64 -d | sh"
    $knownHosts = Join-Path $TempDir 'known_hosts'
    $sshArguments = @(
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', ('UserKnownHostsFile=' + $knownHosts),
        '-o', 'ConnectTimeout=10',
        '-o', 'ServerAliveInterval=5',
        ('root@' + $ComputerName),
        $remoteCommand
    )

    Write-Host "Running first-boot checks over SSH as root@$ComputerName..."
    Write-Host 'If SSH asks for the root password, press Enter. The password is empty.'
    $lines = New-Object System.Collections.Generic.List[string]
    $oldErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $SshPath @sshArguments 2>&1 | ForEach-Object {
            $line = "$_"
            $lines.Add($line)
            Write-Host ('  ' + (Protect-Text $line))
        }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldErrorActionPreference
    }
    $text = ($lines -join "`n")
    if ($code -ne 0) {
        throw "SSH exited with code $code. Check that 'ssh root@$ComputerName' works, then run this script again."
    }
    if ($text.Contains($Token) -or $text -match 'mgst_[A-Za-z0-9_-]{43}') {
        throw 'The SSH check output contained an SDK token. Do not share this output.'
    }
    Assert-Check ($text -match '(?m)^\s*SDK token:\s+present\b') 'musething-setup --show did not report SDK token: present.'
    Assert-Check ($text -match '(?m)^MUSETHING_SETUP_RC=0\s*$') 'musething-setup --show did not exit 0.'
    Assert-Check ($text -match '(?m)^LoadState=loaded\s*$') 'musething-import-token.service is not loaded.'
    Assert-Check ($text -match '(?m)^Result=success\s*$') 'musething-import-token.service did not finish with Result=success.'
    Assert-Check ($text -match '(?m)^ExecMainStatus=0\s*$') 'musething-import-token.service did not exit 0.'
    Assert-Check ($text -match '(?m)^ExecMainStartTimestamp=(?!n/a\s*$).+$') 'musething-import-token.service has no start time; it did not run.'
    Assert-Check ($text -match '(?m)^ExecMainExitTimestamp=(?!n/a\s*$).+$') 'musething-import-token.service has no exit time; it did not finish.'
    Assert-Check ($text -match '(?m)^MUSETHING_ENV_TAIL_ZERO=1\s*$') 'The staged token block at the end of the env partition is not zero.'
    Assert-Check ($text -match '(?m)^MUSETHING_CHECK_END\s*$') 'The first-boot check did not finish.'
    Write-Check 'musething-setup --show reports SDK token: present and does not print the token.'
    Write-Check 'musething-import-token.service ran with Result=success and exit 0.'
    Write-Check 'The staged token block at the end of the env partition is erased.'
}

function Stop-BackgroundProcess {
    param($Process)
    if ($null -eq $Process) {
        return
    }
    try {
        if (-not $Process.HasExited) {
            Stop-Process -Id $Process.Id -Force -ErrorAction SilentlyContinue
            [void]$Process.WaitForExit(3000)
        }
    } catch {
        # The process already stopped.
    }
}

function Close-Cdp {
    if ($null -eq $script:CdpState) {
        return
    }
    try {
        $script:CdpState.Socket.Abort()
    } catch {
        # The browser already closed the socket.
    }
    try {
        $script:CdpState.Socket.Dispose()
    } catch {
        # Ignore cleanup errors.
    }
    try {
        $script:CdpState.Cts.Cancel()
        $script:CdpState.Cts.Dispose()
    } catch {
        # Ignore cleanup errors.
    }
    $script:CdpState = $null
}

$exitCode = 0
$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('musething-flasher-test-' + [guid]::NewGuid().ToString('N'))
$manifestTarget = Join-Parts $repoRoot @('docs', 'flasher', 'latest-dev.json')
$manifestTargetExisted = $false
$previousManifestBytes = $null
$manifestInstalled = $false
$serverProcess = $null
$browserProcess = $null

try {
    $token = ''
    if ($ZipPath) {
        if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) {
            throw "Image ZIP not found: $ZipPath"
        }
        $ZipPath = (Resolve-Path -LiteralPath $ZipPath).Path
    }
    if ($TokenFile -and -not (Test-Path -LiteralPath $TokenFile -PathType Leaf)) {
        throw "Token file not found: $TokenFile"
    }
    if ($LatestManifest -and -not (Test-Path -LiteralPath $LatestManifest -PathType Leaf)) {
        throw "Manifest file not found: $LatestManifest"
    }
    New-Item -ItemType Directory -Force -Path $tempRoot | Out-Null
    Write-Host 'Muse Thing browser flasher check' -ForegroundColor Cyan

    Write-Step 'Finding the dev image and release manifest'
    $manifestPath = Resolve-ManifestFile -RepoRoot $repoRoot -RequestedPath $LatestManifest -Repository $Repo -TempRoot $tempRoot
    $manifest = Read-ManifestJson -Path $manifestPath
    $ZipPath = Resolve-ImageZip -RequestedPath $ZipPath -RepoRoot $repoRoot -Manifest $manifest -Repository $Repo -TempRoot $tempRoot
    $zipRoot = Resolve-Path -LiteralPath $ZipPath
    $ZipPath = $zipRoot.Path
    $zipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $checksum = Get-ChecksumLine -ResolvedZipPath $ZipPath -ZipHash $zipHash
    $zipInfo = Get-Item -LiteralPath $ZipPath
    Write-Host "  Image: $ZipPath"
    Write-Host "  Size:  $([math]::Round($zipInfo.Length / 1MB, 1)) MiB"
    Write-Host "  SHA-256: $zipHash"
    Write-Host "  Expected checksum source: $($checksum.Source)"
    Write-Host "  Latest release: $([string](Get-Prop $manifest 'tag'))"

    $token = Read-SdkToken -Path $TokenFile

    Write-Step 'Starting the local flasher server'
    if ($Port -eq 0) {
        $Port = Get-FreeTcpPort
    }
    $manifestSource = (Resolve-Path -LiteralPath $manifestPath).Path
    $sameManifest = [string]::Equals($manifestSource, $manifestTarget, [System.StringComparison]::OrdinalIgnoreCase)
    if (-not $sameManifest) {
        $manifestTargetExisted = Test-Path -LiteralPath $manifestTarget -PathType Leaf
        if ($manifestTargetExisted) {
            $previousManifestBytes = [System.IO.File]::ReadAllBytes($manifestTarget)
        }
        Copy-Item -LiteralPath $manifestSource -Destination $manifestTarget -Force
        $manifestInstalled = $true
    }
    $serverProcess = Start-FlasherServer -RepoRoot $repoRoot -PortNumber $Port -LogDir (Join-Path $tempRoot 'server')
    $flasherUrl = "http://127.0.0.1:$Port/flasher/"
    Write-Host "  Flasher URL: $flasherUrl"

    $browser = Find-Browser -RequestedPath $BrowserPath
    $browserProfile = Join-Path $tempRoot 'browser-profile'
    New-Item -ItemType Directory -Force -Path $browserProfile | Out-Null
    $debugPort = Get-FreeTcpPort
    Write-Step "Opening the flasher page in $([System.IO.Path]::GetFileName($browser))"
    $browserArguments = @(
        "--remote-debugging-port=$debugPort",
        ('--user-data-dir="' + $browserProfile + '"'),
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-features=msEdgeFirstRunExperience',
        '--new-window',
        $flasherUrl
    )
    $browserProcess = Start-Process -FilePath $browser -ArgumentList $browserArguments -PassThru
    $target = Wait-BrowserTarget -DebugPort $debugPort -TimeoutSeconds 30 -BrowserProcess $browserProcess
    $webSocketUrl = [string](Get-Prop $target 'webSocketDebuggerUrl')
    if (-not $webSocketUrl) {
        throw 'The browser page has no debugging WebSocket URL.'
    }
    Connect-Cdp -WebSocketUrl $webSocketUrl
    $targetUrl = [string](Get-Prop $target 'url')
    if ($targetUrl -notlike '*/flasher/*') {
        Invoke-Cdp -Method 'Page.navigate' -Params @{ url = $flasherUrl } | Out-Null
        Start-Sleep -Milliseconds 750
    }

    $precheck = Invoke-Prechecks -ResolvedZipPath $ZipPath -ZipHash $zipHash -ChecksumLine $checksum.Line -Manifest $manifest -Token $token

    if (-not $ChecksOnly) {
        Write-Step 'Preparing the Car Thing'
        if (-not (Wait-ForMaskrom -Seconds $MaskromWaitSeconds)) {
            throw "The Car Thing was not found in maskrom mode (1b8e:c003) within $MaskromWaitSeconds seconds. Unplug it, hold presets 1 and 4, plug in the USB-C data cable, release the buttons, and run the script again. If Windows still does not detect it, install the Terbium driver from https://driver.terbium.app/get."
        }
        Invoke-BrowserFlash -BaseSteps $precheck.BaseSteps -Token $token -WaitSeconds $FlashWaitSeconds

        Write-Step 'Waiting for the first boot and checking the token import'
        Write-Host 'Wait for the Car Thing to restart in device mode. Replug USB if it does not reconnect.'
        $sshCommand = Get-Command ssh.exe -ErrorAction SilentlyContinue
        if (-not $sshCommand) {
            $sshCommand = Get-Command ssh -ErrorAction SilentlyContinue
        }
        if (-not $sshCommand) {
            throw 'The Windows OpenSSH client (ssh) was not found. Install OpenSSH Client, then run the script again.'
        }
        $sshHost = Wait-ForSshHost -PreferredHost $DeviceHost -Seconds $BootWaitSeconds
        Invoke-DeviceChecks -SshPath $sshCommand.Source -ComputerName $sshHost -TempDir $tempRoot -Token $token
    }

    Write-Host ''
    if ($ChecksOnly) {
        Write-Host 'Browser checks passed. -ChecksOnly stopped before flashing.' -ForegroundColor Green
    } else {
        Write-Host 'All browser flasher checks passed.' -ForegroundColor Green
    }
    Write-Host "  Latest release card: $($precheck.LatestTag)"
    Write-Host "  Image ZIP: $ZipPath"
    Write-Host "  Image SHA-256: $zipHash"
    if (-not $ChecksOnly) {
        Write-Host '  Token was not printed and the staged block was erased.'
    }
} catch {
    Write-Host ''
    Write-Host ('FAILED: ' + (Protect-Text ([string]$_.Exception.Message))) -ForegroundColor Red
    $exitCode = 1
} finally {
    Close-Cdp
    Stop-BackgroundProcess -Process $browserProcess
    Stop-BackgroundProcess -Process $serverProcess
    if ($manifestInstalled) {
        try {
            if ($manifestTargetExisted) {
                [System.IO.File]::WriteAllBytes($manifestTarget, $previousManifestBytes)
            } else {
                Remove-Item -LiteralPath $manifestTarget -Force -ErrorAction SilentlyContinue
            }
        } catch {
            Write-Warning "Could not restore $manifestTarget. Remove it if it was only created for this test."
        }
    }
    Start-Sleep -Milliseconds 300
    try {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    } catch {
        # Leave the temp folder if Windows still has a file open.
    }
}

if ($exitCode -ne 0) {
    exit $exitCode
}
