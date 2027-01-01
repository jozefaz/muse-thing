#requires -Version 5.1
<#
.SYNOPSIS
Installs Podman when it is missing and runs a GitHub Actions runner in a
Podman container on Windows 11.

.DESCRIPTION
The script:
  1. Checks for podman.exe. If Podman is missing, it starts installation with
     winget (RedHat.Podman), or with the official Podman Windows installer
     when winget is not available or fails.
  2. Creates and starts a Podman machine when needed. A new machine needs
     WSL 2; the script checks WSL and starts its installation when run as
     Administrator.
  3. Pulls the runner image (myoung34/github-runner:latest by default) and
     starts a container with persistent runner data and work volumes.
  4. Registers the runner with a repository using a registration token. The
     script asks for the token securely, or uses -RegistrationToken, or gets a
     short-lived token with -Pat.

The runner container uses the label "musething-yocto" by default. This is the
community myoung34/github-runner image, not the minimal official runner image.
The container handles jobs that run directly in the container. Jobs that launch
nested containers, such as the kas image build in the release workflow, need
container-engine access that this script does not add.

.PARAMETER RepoUrl
Repository URL, for example https://github.com/jozefaz/muse-thing.
OWNER/REPO shorthand is also accepted.

.PARAMETER RunnerName
Runner name shown in GitHub. Defaults to COMPUTERNAME-musething.

.PARAMETER Labels
Custom runner labels. Defaults to musething-yocto.

.PARAMETER RegistrationToken
GitHub runner registration token from Settings -> Actions -> Runners -> New
self-hosted runner. The token expires after one hour. If omitted, the script
asks for it. Can also come from the GITHUB_RUNNER_TOKEN environment variable.

.PARAMETER Pat
GitHub personal access token with permission to manage repository runners.
The script uses it once to create a short-lived registration token. If
omitted, the script reads GITHUB_PAT. Not used when RegistrationToken is set.

.PARAMETER Image
Runner container image. Defaults to myoung34/github-runner:latest. The image
must accept the myoung34 runner environment variables.

.PARAMETER Recreate
Removes the existing runner container and saved runner login data, then
creates a fresh container. You need a new registration token.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\setup-podman-runner.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\setup-podman-runner.ps1 `
  -RepoUrl https://github.com/jozefaz/muse-thing `
  -Labels musething-yocto -MemoryMb 16384

.NOTES
Run this script from an interactive PowerShell window. The first run can show
Windows permission prompts for winget, WSL, or the Podman installer. To use a
PAT, set GITHUB_PAT in the environment for this session and omit
-RegistrationToken; the script turns it into a short-lived registration token.
The container keeps the registration token in its environment, so local Podman
users can read it with podman inspect. The token expires after about one hour.
#>
[CmdletBinding()]
param(
    [string]$RepoUrl = 'https://github.com/jozefaz/muse-thing',
    [string]$RunnerName = '',
    [string[]]$Labels = @('musething-yocto'),
    [Alias('Token')]
    [string]$RegistrationToken = $env:GITHUB_RUNNER_TOKEN,
    [string]$Pat = $env:GITHUB_PAT,
    [string]$Image = 'myoung34/github-runner:latest',
    [string]$ContainerName = 'musething-github-runner',
    [string]$DataVolume = 'musething-runner-data',
    [string]$WorkVolume = 'musething-runner-work',
    [string]$MachineName = '',
    [int]$Cpus = 4,
    [int]$MemoryMb = 8192,
    [int]$DiskSizeGb = 100,
    [switch]$Recreate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Test-IsWindows {
    return ($env:OS -eq 'Windows_NT')
}

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Update-SessionPath {
    $parts = New-Object System.Collections.Generic.List[string]
    foreach ($entry in (($env:Path -split ';') + ([Environment]::GetEnvironmentVariable('Path', 'Machine') -split ';') + ([Environment]::GetEnvironmentVariable('Path', 'User') -split ';'))) {
        if ($entry -and -not $parts.Contains($entry)) {
            $parts.Add($entry)
        }
    }
    $env:Path = ($parts -join ';')
}

function Find-Podman {
    $command = Get-Command podman.exe -ErrorAction SilentlyContinue
    if (-not $command) {
        $command = Get-Command podman -ErrorAction SilentlyContinue
    }
    if ($command) {
        return $command.Source
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    $programFiles = [Environment]::GetEnvironmentVariable('ProgramFiles')
    $programFilesX86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    $localAppData = [Environment]::GetEnvironmentVariable('LOCALAPPDATA')
    if ($programFiles) {
        $candidates.Add((Join-Path $programFiles 'RedHat\Podman\podman.exe'))
    }
    if ($programFilesX86) {
        $candidates.Add((Join-Path $programFilesX86 'RedHat\Podman\podman.exe'))
    }
    if ($localAppData) {
        $candidates.Add((Join-Path $localAppData 'Programs\Podman\podman.exe'))
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string[]]$Arguments = @(),
        [switch]$Capture,
        [switch]$AllowFailure
    )

    # Windows PowerShell 5.1 can turn native stderr into a terminating error
    # when ErrorActionPreference is Stop and stderr is redirected. Read the
    # exit code ourselves instead.
    $oldErrorActionPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $lines = @(& $FilePath @Arguments 2>&1)
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldErrorActionPreference
    }
    $text = (($lines | ForEach-Object { "$_" }) -join [Environment]::NewLine).Trim()
    if ($code -ne 0 -and -not $AllowFailure) {
        $shownArgs = $Arguments -join ' '
        throw "Command failed with exit code ${code}: $FilePath $shownArgs`n$text"
    }
    if ($Capture) {
        return [pscustomobject]@{ ExitCode = $code; Output = $text }
    }
    if ($text) {
        Write-Host $text
    }
}

function Get-ObjectValue {
    param($Object, [string]$Name)
    if ($null -eq $Object) {
        return $null
    }
    $property = $Object.PSObject.Properties[$Name]
    if ($property) {
        return $property.Value
    }
    return $null
}

function Install-PodmanFromGitHub {
    Write-Host "Downloading the official Podman installer from GitHub..."
    $headers = @{
        Accept     = 'application/vnd.github+json'
        'User-Agent' = 'musething-podman-runner-script'
    }
    try {
        $release = Invoke-RestMethod -Uri 'https://api.github.com/repos/podman-container-tools/podman/releases/latest' -Headers $headers -UseBasicParsing
    } catch {
        throw "Could not read Podman release information. Install Podman from https://github.com/podman-container-tools/podman/releases/latest and run this script again. $($_.Exception.Message)"
    }

    $architecture = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
    if ($architecture -eq 'X64') {
        $assetName = 'podman-installer-windows-amd64.exe'
    } elseif ($architecture -eq 'Arm64') {
        $assetName = 'podman-installer-windows-arm64.exe'
    } else {
        throw "Unsupported Windows architecture: $architecture"
    }

    $asset = $null
    foreach ($item in @($release.assets)) {
        if ((Get-ObjectValue $item 'name') -eq $assetName) {
            $asset = $item
            break
        }
    }
    if ($null -eq $asset) {
        throw "The latest Podman release has no $assetName asset. Install Podman from https://github.com/podman-container-tools/podman/releases/latest and run this script again."
    }

    $downloadUrl = Get-ObjectValue $asset 'browser_download_url'
    $installerPath = Join-Path $env:TEMP $assetName
    $oldProgress = $ProgressPreference
    try {
        $ProgressPreference = 'SilentlyContinue'
        Write-Host "Downloading $assetName..."
        Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -UseBasicParsing
    } finally {
        $ProgressPreference = $oldProgress
    }

    $digest = Get-ObjectValue $asset 'digest'
    if ($digest -and ("$digest").StartsWith('sha256:')) {
        $expected = ("$digest").Substring(7).ToLowerInvariant()
        $actual = (Get-FileHash -LiteralPath $installerPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) {
            Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
            throw "The downloaded Podman installer hash does not match the GitHub release digest."
        }
    }

    Write-Host "Starting the Podman installer. Complete its prompts, including any Windows permission prompt."
    $process = Start-Process -FilePath $installerPath -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        throw "The Podman installer exited with code $($process.ExitCode)."
    }
}

function Install-Podman {
    Write-Host "Podman is not installed. Starting Podman installation..."
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "Installing RedHat.Podman with winget..."
        $wingetResult = Invoke-Native -FilePath $winget.Source -Arguments @('install', '--id', 'RedHat.Podman', '--exact', '--accept-package-agreements', '--accept-source-agreements') -Capture -AllowFailure
        if ($wingetResult.Output) {
            Write-Host $wingetResult.Output
        }
        $wingetCode = $wingetResult.ExitCode
        Update-SessionPath
        $found = Find-Podman
        if ($found) {
            return $found
        }
        if ($wingetCode -ne 0) {
            Write-Warning "winget install returned exit code $wingetCode. Using the official Podman installer instead."
        } else {
            throw "winget reported success, but podman.exe was not found. Open a new PowerShell window and run this script again."
        }
    } else {
        Write-Warning "winget is not available. Using the official Podman installer instead."
    }

    Install-PodmanFromGitHub
    Update-SessionPath
    $found = Find-Podman
    if (-not $found) {
        throw "The Podman installer finished, but podman.exe was not found. Open a new PowerShell window and run this script again."
    }
    return $found
}

function Ensure-WslForNewMachine {
    $wsl = Get-Command wsl.exe -ErrorAction SilentlyContinue
    if ($wsl) {
        $status = Invoke-Native -FilePath $wsl.Source -Arguments @('--status') -Capture -AllowFailure
        if ($status.ExitCode -eq 0) {
            return
        }
    }

    Write-Host "WSL 2 is required before Podman can create its first machine on Windows."
    if (-not $wsl) {
        throw "wsl.exe was not found. Install WSL 2 from an Administrator PowerShell with 'wsl --install --no-distribution', restart Windows if asked, then run this script again."
    }
    if (-not (Test-IsAdmin)) {
        throw "WSL 2 is not ready. Open an Administrator PowerShell, run 'wsl --install --no-distribution', restart Windows if asked, then run this script again."
    }

    Write-Host "Starting WSL 2 installation without a Linux distribution..."
    $result = Invoke-Native -FilePath $wsl.Source -Arguments @('--install', '--no-distribution') -Capture -AllowFailure
    if ($result.Output) {
        Write-Host $result.Output
    }
    if ($result.ExitCode -ne 0) {
        throw "WSL 2 installation failed. Run 'wsl --install --no-distribution' in an Administrator PowerShell, restart Windows if asked, then run this script again."
    }
    throw "WSL 2 installation started or finished. Restart Windows if asked, open a new PowerShell window, and run this script again."
}

function Get-PodmanMachines {
    param([string]$Podman)
    $result = Invoke-Native -FilePath $Podman -Arguments @('machine', 'list', '--format', 'json') -Capture -AllowFailure
    if ($result.ExitCode -ne 0 -or -not $result.Output) {
        return @()
    }
    try {
        return @($result.Output | ConvertFrom-Json)
    } catch {
        return @()
    }
}

function Resolve-PodmanMachine {
    param(
        [string]$Podman,
        [string]$RequestedName,
        [int]$MachineCpus,
        [int]$MachineMemoryMb,
        [int]$MachineDiskGb
    )

    $machines = @(Get-PodmanMachines -Podman $Podman)
    $machine = $null

    if ($RequestedName) {
        foreach ($item in $machines) {
            if ("$(Get-ObjectValue $item 'Name')" -ieq $RequestedName) {
                $machine = $item
                break
            }
        }
        if (-not $machine -and $machines.Count -gt 0) {
            $existingNames = ($machines | ForEach-Object { "$(Get-ObjectValue $_ 'Name')" }) -join ', '
            throw "Podman machine '$RequestedName' does not exist. Existing machines: $existingNames"
        }
    } elseif ($machines.Count -gt 0) {
        $machine = $machines[0]
        foreach ($item in $machines) {
            if ("$(Get-ObjectValue $item 'Name')" -eq 'podman-machine-default') {
                $machine = $item
                break
            }
        }
    }

    $name = $RequestedName
    if ($machine) {
        $name = "$(Get-ObjectValue $machine 'Name')"
    } elseif (-not $name) {
        $name = 'podman-machine-default'
    }

    if ($null -eq $machine) {
        Ensure-WslForNewMachine
        Write-Host "Creating Podman machine '$name' (CPUs: $MachineCpus, memory: $MachineMemoryMb MiB, disk: $MachineDiskGb GiB)..."
        try {
            Invoke-Native -FilePath $Podman -Arguments @('machine', 'init', '--cpus', "$MachineCpus", '--memory', "$MachineMemoryMb", '--disk-size', "$MachineDiskGb", $name) -Capture | Out-Null
        } catch {
            throw "Podman machine creation failed. If it mentions WSL, run 'wsl --install --no-distribution' in an Administrator PowerShell, restart Windows, and run this script again.`n$($_.Exception.Message)"
        }
        $machines = @(Get-PodmanMachines -Podman $Podman)
        foreach ($item in $machines) {
            if ("$(Get-ObjectValue $item 'Name')" -ieq $name) {
                $machine = $item
                break
            }
        }
    }

    $running = $false
    if ($machine) {
        $running = [bool](Get-ObjectValue $machine 'Running')
    }
    if (-not $running) {
        Write-Host "Starting Podman machine '$name'..."
        try {
            Invoke-Native -FilePath $Podman -Arguments @('machine', 'start', $name) -Capture | Out-Null
        } catch {
            throw "Podman machine start failed. If it mentions WSL, run 'wsl --install --no-distribution' in an Administrator PowerShell, restart Windows, and run this script again.`n$($_.Exception.Message)"
        }
    }

    $ready = $false
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        $info = Invoke-Native -FilePath $Podman -Arguments @('info', '--format', '{{.Host.Arch}}') -Capture -AllowFailure
        if ($info.ExitCode -eq 0) {
            $ready = $true
            break
        }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {
        throw "Podman machine '$name' did not become ready. Check 'podman machine list' and try 'podman machine start $name'."
    }
    return $name
}

function Resolve-RepoUrl {
    param([string]$Value)
    $url = "$Value".Trim().TrimEnd('/')
    if ($url -notmatch '^https?://') {
        $url = "https://github.com/$url"
    }
    if ($url -notmatch '^https://[^/]+/[^/]+/[^/]+$') {
        throw "RepoUrl must be an https:// URL such as https://github.com/jozefaz/muse-thing."
    }
    return $url
}

function Resolve-RunnerName {
    param([string]$Value)
    $name = "$Value".Trim()
    if (-not $name) {
        $base = $env:COMPUTERNAME
        if (-not $base) {
            $base = 'windows'
        }
        $base = ($base -replace '[^A-Za-z0-9._-]', '-')
        if ($base.Length -gt 50) {
            $base = $base.Substring(0, 50)
        }
        $name = "$base-musething"
    }
    if ($name.Length -gt 64) {
        $name = $name.Substring(0, 64)
    }
    if ($name -notmatch '^[A-Za-z0-9._-]+$') {
        throw "RunnerName can contain only letters, digits, dot, dash, and underscore: '$name'"
    }
    return $name
}

function Get-RegistrationTokenFromPat {
    param([string]$RepoUrlValue, [string]$GitHubPat)
    if ($RepoUrlValue -match '^https://github\.com/([^/]+)/([^/]+)$') {
        $owner = $Matches[1]
        $repo = $Matches[2]
    } else {
        throw "-Pat automatic token creation supports https://github.com/OWNER/REPO only. Pass -RegistrationToken instead."
    }
    $uri = "https://api.github.com/repos/$owner/$repo/actions/runners/registration-token"
    $headers = @{
        Authorization          = "Bearer $GitHubPat"
        Accept                 = 'application/vnd.github+json'
        'X-GitHub-Api-Version' = '2022-11-28'
        'User-Agent'           = 'musething-podman-runner-script'
    }
    try {
        $response = Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -UseBasicParsing
    } catch {
        throw "Could not create a runner registration token from the PAT. Check that the token can administer this repository's self-hosted runners. $($_.Exception.Message)"
    }
    $token = Get-ObjectValue $response 'token'
    if (-not $token) {
        throw "GitHub did not return a runner registration token."
    }
    return "$token"
}

function Read-RunnerRegistrationToken {
    param([string]$RepoUrlValue)
    Write-Host "Create a self-hosted runner token on this page:"
    Write-Host "  $RepoUrlValue/settings/actions/runners/new"
    Write-Host "Choose Linux x64 if asked. Copy only the token from the ./config.sh command; do not run the download commands."
    $secure = Read-Host "Paste the runner registration token" -AsSecureString
    if ($null -eq $secure) {
        throw "No runner registration token was entered."
    }
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $value = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    $value = "$value".Trim()
    if (-not $value -or $value -match '\s') {
        throw "The runner registration token is empty or contains whitespace."
    }
    return $value
}

function Get-ContainerSetting {
    param([string]$Podman, [string]$Name, [string]$Key)
    $result = Invoke-Native -FilePath $Podman -Arguments @('inspect', '--format', '{{range .Config.Env}}{{println .}}{{end}}', $Name) -Capture -AllowFailure
    if ($result.ExitCode -ne 0) {
        return $null
    }
    foreach ($line in ($result.Output -split "`r?`n")) {
        if ($line.StartsWith("$Key=")) {
            return $line.Substring($Key.Length + 1)
        }
    }
    return $null
}

function Wait-RunnerReady {
    param(
        [string]$Podman,
        [string]$Name,
        [int]$TimeoutSeconds = 40
    )

    for ($attempt = 0; $attempt -lt $TimeoutSeconds; $attempt++) {
        Start-Sleep -Seconds 1
        $state = Invoke-Native -FilePath $Podman -Arguments @('inspect', '--format', '{{.State.Running}}', $Name) -Capture -AllowFailure
        if ($state.ExitCode -ne 0 -or $state.Output.Trim() -ne 'true') {
            $logs = Invoke-Native -FilePath $Podman -Arguments @('logs', '--tail', '60', $Name) -Capture -AllowFailure
            if ($logs.Output) { Write-Host $logs.Output }
            throw "Runner container '$Name' stopped during startup. Check the logs above, then run this script with -Recreate and a new registration token."
        }
        $logs = Invoke-Native -FilePath $Podman -Arguments @('logs', '--tail', '80', $Name) -Capture -AllowFailure
        if ($logs.ExitCode -eq 0 -and $logs.Output -match 'Listening for Jobs') {
            return $true
        }
    }
    Write-Warning "The runner container is running, but 'Listening for Jobs' has not appeared in its logs yet."
    $logs = Invoke-Native -FilePath $Podman -Arguments @('logs', '--tail', '40', $Name) -Capture -AllowFailure
    if ($logs.Output) { Write-Host $logs.Output }
    return $false
}

function Show-RunnerSummary {
    param(
        [string]$Podman,
        [string]$Name,
        [string]$Repo,
        [string]$Runner,
        [string]$RunnerLabels,
        [string]$Machine,
        [bool]$Listening = $false
    )

    $actualRepo = Get-ContainerSetting -Podman $Podman -Name $Name -Key 'REPO_URL'
    $actualRunner = Get-ContainerSetting -Podman $Podman -Name $Name -Key 'RUNNER_NAME'
    $actualLabels = Get-ContainerSetting -Podman $Podman -Name $Name -Key 'LABELS'
    if ($actualRepo) { $Repo = $actualRepo }
    if ($actualRunner) { $Runner = $actualRunner }
    if ($actualLabels) { $RunnerLabels = $actualLabels }
    $firstLabel = ($RunnerLabels -split ',')[0]

    Write-Host ""
    if ($Listening) {
        Write-Host "Runner container is ready."
    } else {
        Write-Host "Runner container is running. Check the logs to confirm it is listening."
    }
    Write-Host "  Container:     $Name"
    Write-Host "  Podman machine: $Machine"
    Write-Host "  Runner name:   $Runner"
    Write-Host "  Labels:        $RunnerLabels"
    Write-Host "  Repository:    $Repo"
    Write-Host "  GitHub page:   $Repo/settings/actions/runners"
    Write-Host "  Logs:          & '$Podman' logs -f $Name"
    Write-Host "  Stop:          & '$Podman' stop $Name"
    Write-Host "  Start:         & '$Podman' start $Name"
    Write-Host "  Recreate:      powershell -ExecutionPolicy Bypass -File .\scripts\setup-podman-runner.ps1 -Recreate"
    Write-Host ""
    Write-Host "Set the repository variable MUSETHING_BUILD_RUNNER to '$firstLabel' in"
    Write-Host "Settings -> Secrets and variables -> Actions -> Variables if your jobs need"
    Write-Host "this runner and its tools. Jobs that launch nested containers, such as the kas"
    Write-Host "image build, need extra container-engine access; this script does not mount"
    Write-Host "the host Podman socket."
    Write-Host "After a Windows restart, run 'podman machine start $Machine' and then"
    Write-Host "'podman start $Name' if the runner does not start by itself."
}

try {
    if (-not (Test-IsWindows)) {
        throw "This script is for Windows 11."
    }
    if ($Cpus -lt 1 -or $MemoryMb -lt 2048 -or $DiskSizeGb -lt 50) {
        throw "Use at least 1 CPU, 2048 MiB memory, and 50 GiB disk for the Podman machine."
    }
    if ($Labels.Count -eq 0) {
        throw "Add at least one runner label."
    }
    foreach ($label in $Labels) {
        if (-not $label -or $label -match '[,\s]') {
            throw "Runner labels must not be empty or contain commas or spaces: '$label'"
        }
    }

    Write-Step "Checking for Podman"
    Update-SessionPath
    $podman = Find-Podman
    if ($podman) {
        Write-Host "Podman found: $podman"
    } else {
        $podman = Install-Podman
        Write-Host "Podman installed: $podman"
    }

    if ($MemoryMb -lt 15000) {
        Write-Warning "The Podman machine gets $MemoryMb MiB memory. A clean Yocto build recommends 16 GB. Use -MemoryMb 16384 if this laptop has enough RAM."
    }

    $repo = Resolve-RepoUrl -Value $RepoUrl
    $runner = Resolve-RunnerName -Value $RunnerName
    $labelText = $Labels -join ','

    Write-Step "Checking the Podman machine"
    $machine = Resolve-PodmanMachine -Podman $podman -RequestedName $MachineName -MachineCpus $Cpus -MachineMemoryMb $MemoryMb -MachineDiskGb $DiskSizeGb
    Write-Host "Podman machine is running: $machine"

    Write-Step "Checking the runner container"
    $existsResult = Invoke-Native -FilePath $podman -Arguments @('container', 'exists', $ContainerName) -Capture -AllowFailure
    $containerExists = ($existsResult.ExitCode -eq 0)

    if ($containerExists -and -not $Recreate) {
        $actualRepo = Get-ContainerSetting -Podman $podman -Name $ContainerName -Key 'REPO_URL'
        $actualRunner = Get-ContainerSetting -Podman $podman -Name $ContainerName -Key 'RUNNER_NAME'
        $actualLabels = Get-ContainerSetting -Podman $podman -Name $ContainerName -Key 'LABELS'
        if ($actualRepo -and $actualRepo -ne $repo) {
            Write-Warning "Existing container uses REPO_URL '$actualRepo', not '$repo'. Use -Recreate to change it."
        }
        if ($actualRunner -and $actualRunner -ne $runner) {
            Write-Warning "Existing container uses RUNNER_NAME '$actualRunner', not '$runner'. Use -Recreate to change it."
        }
        if ($actualLabels -and $actualLabels -ne $labelText) {
            Write-Warning "Existing container uses LABELS '$actualLabels', not '$labelText'. Use -Recreate to change it."
        }
        $state = Invoke-Native -FilePath $podman -Arguments @('inspect', '--format', '{{.State.Running}}', $ContainerName) -Capture -AllowFailure
        if ($state.ExitCode -eq 0 -and $state.Output.Trim() -eq 'true') {
            Write-Host "Runner container '$ContainerName' is already running."
            Show-RunnerSummary -Podman $podman -Name $ContainerName -Repo $repo -Runner $runner -RunnerLabels $labelText -Machine $machine
            exit 0
        }
        if ($state.ExitCode -eq 0) {
            Write-Host "Starting existing runner container '$ContainerName'..."
            Invoke-Native -FilePath $podman -Arguments @('start', $ContainerName) -Capture | Out-Null
            $listening = Wait-RunnerReady -Podman $podman -Name $ContainerName
            Show-RunnerSummary -Podman $podman -Name $ContainerName -Repo $repo -Runner $runner -RunnerLabels $labelText -Machine $machine -Listening $listening
            exit 0
        }
    }

    if ($RegistrationToken) {
        $token = "$RegistrationToken".Trim()
        if (-not $token -or $token -match '\s') {
            throw "The runner registration token is empty or contains whitespace."
        }
    } elseif ($Pat) {
        Write-Step "Creating a runner registration token with the PAT"
        $token = Get-RegistrationTokenFromPat -RepoUrlValue $repo -GitHubPat $Pat
    } else {
        Write-Step "Getting a runner registration token"
        $token = Read-RunnerRegistrationToken -RepoUrlValue $repo
    }

    if ($containerExists) {
        Write-Step "Removing the existing runner container"
        Invoke-Native -FilePath $podman -Arguments @('rm', '-f', $ContainerName) -Capture | Out-Null
    }

    $dataVolumeExists = (Invoke-Native -FilePath $podman -Arguments @('volume', 'inspect', $DataVolume) -Capture -AllowFailure).ExitCode -eq 0
    if ($dataVolumeExists) {
        Write-Host "Removing saved runner login data volume '$DataVolume' so the new token is used..."
        Invoke-Native -FilePath $podman -Arguments @('volume', 'rm', $DataVolume) -Capture | Out-Null
    }
    if ((Invoke-Native -FilePath $podman -Arguments @('volume', 'inspect', $WorkVolume) -Capture -AllowFailure).ExitCode -ne 0) {
        Invoke-Native -FilePath $podman -Arguments @('volume', 'create', $WorkVolume) -Capture | Out-Null
    }
    Invoke-Native -FilePath $podman -Arguments @('volume', 'create', $DataVolume) -Capture | Out-Null

    Write-Step "Pulling the runner image"
    Write-Host "Image: $Image"
    Invoke-Native -FilePath $podman -Arguments @('pull', $Image) | Out-Null

    Write-Step "Starting the runner container"
    $previousToken = [Environment]::GetEnvironmentVariable('RUNNER_TOKEN', 'Process')
    [Environment]::SetEnvironmentVariable('RUNNER_TOKEN', $token, 'Process')
    try {
        $runArgs = @(
            'run', '-d',
            '--name', $ContainerName,
            '--restart=unless-stopped',
            '--volume', "${DataVolume}:/runner/data",
            '--volume', "${WorkVolume}:/runner/work",
            '--env', 'RUNNER_SCOPE=repo',
            '--env', "REPO_URL=$repo",
            '--env', "RUNNER_NAME=$runner",
            '--env', "LABELS=$labelText",
            '--env', 'RUNNER_WORKDIR=/runner/work',
            '--env', 'CONFIGURED_ACTIONS_RUNNER_FILES_DIR=/runner/data',
            '--env', 'DISABLE_AUTOMATIC_DEREGISTRATION=true',
            '--env', 'DISABLE_AUTO_UPDATE=true',
            '--env', 'UNSET_CONFIG_VARS=true',
            '--env', 'RUNNER_TOKEN',
            $Image
        )
        Invoke-Native -FilePath $podman -Arguments $runArgs -Capture | Out-Null
    } finally {
        if ($null -eq $previousToken) {
            Remove-Item Env:RUNNER_TOKEN -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable('RUNNER_TOKEN', $previousToken, 'Process')
        }
    }

    $listening = Wait-RunnerReady -Podman $podman -Name $ContainerName
    Show-RunnerSummary -Podman $podman -Name $ContainerName -Repo $repo -Runner $runner -RunnerLabels $labelText -Machine $machine -Listening $listening
} catch {
    Write-Host ""
    Write-Host ("ERROR: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
