#requires -Version 5.1
<#
.SYNOPSIS
Starts a Muse Thing image build on Windows with local Podman or GitHub Actions.

.DESCRIPTION
Choose a build method:
  - podman: run the Siemens kas container directly with Windows Podman. This
    avoids nested containers. It mounts the repository into /repo and /work,
    pulls ghcr.io/siemens/kas/kas:5.5, and builds the selected image target.
  - github: dispatch the "Build images and publish release" workflow with the
    GitHub CLI (gh), wait for it, and download the flashable ZIP and .sha256.
    When gh is missing or not logged in, the script downloads the latest dev
    image ZIP and its .sha256 from GitHub Releases and verifies the checksum.
    If that download fails, it opens the workflow page and prints the inputs.
  - auto: use podman when Podman is installed, otherwise github.

A clean Yocto build needs about 50 GiB of free disk and 16 GiB RAM, and it can
take hours. Local Podman builds write into build\ in this repository. GitHub
hosted runners need a larger runner or a self-hosted runner set through the
MUSETHING_BUILD_RUNNER repository variable; see the runbook.

.PARAMETER Method
Build method: auto, podman, github (or actions). Defaults to auto.

.PARAMETER Tag
Release tag for GitHub Actions, for example dev-image-2027-01-15. Defaults to
a timestamped tag such as dev-image-20270101-153000. Ignored by Podman builds.

.PARAMETER ReleaseSet
Images to build: dev (musething-dev-image), prod (musething-prod-image), or
all (every target in kas/musething.yml). Defaults to dev.

.PARAMETER Prerelease
For GitHub Actions: mark the published release as a prerelease. Default true.
Pass -Prerelease $false for a full release.

.PARAMETER DryRun
For GitHub Actions: run the build and validation workflow but skip publish.
For Podman: validate inputs and print the podman commands without running them.

.PARAMETER CleanBuild
For GitHub Actions: delete build/ on a self-hosted runner before building.

.PARAMETER HardwareVerified
For GitHub Actions: mark the release as hardware verified. Needs
-HardwareEvidenceUrl with an https:// link.

.PARAMETER HardwareEvidenceUrl
HTTPS link to hardware validation evidence.

.PARAMETER Ref
Git branch or ref to run the GitHub Actions workflow on. Defaults to the
current git branch, or the repository default branch when detached.

.PARAMETER Repo
GitHub repository as owner/name. Defaults to the origin remote.

.PARAMETER DownloadDir
Folder for downloaded GitHub release files, including the no-gh fallback.
Defaults to %USERPROFILE%\Downloads\musething.

.PARAMETER NoWait
For GitHub Actions: dispatch the workflow and return without waiting or
downloading files.

.PARAMETER NoOpen
Do not open a browser when the GitHub CLI is unavailable and the release
download fallback fails.

.PARAMETER KasImage
Container image for local Podman builds. Defaults to
ghcr.io/siemens/kas/kas:5.5.

.PARAMETER SkipDiskCheck
Skip the 50 GiB free disk check for local Podman builds.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Method github -Tag dev-image-2027-01-15 -ReleaseSet dev

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Method podman -ReleaseSet dev

.NOTES
The local Podman build uses the same kas 5.5 container image as the workflow,
but calls "podman run ... kas build" directly instead of kas-container. It has
not been run on real Windows hardware in this repository yet. When gh is
missing or not logged in, the GitHub method reads the public GitHub Releases
API and downloads the latest dev image ZIP and .sha256 without a GitHub login.
After a build or download, use .\scripts\start-flasher.ps1 (browser) or
.\scripts\flash-windows.ps1 (flashthing-cli) with the printed ZIP path.
#>
[CmdletBinding()]
param(
    [Alias('actions')]
    [ValidateSet('auto', 'podman', 'github')]
    [string]$Method = 'auto',
    [string]$Tag = '',
    [ValidateSet('dev', 'prod', 'all')]
    [string]$ReleaseSet = 'dev',
    [bool]$Prerelease = $true,
    [switch]$DryRun,
    [switch]$CleanBuild,
    [switch]$HardwareVerified,
    [string]$HardwareEvidenceUrl = '',
    [string]$Ref = '',
    [string]$Repo = '',
    [string]$DownloadDir = '',
    [switch]$NoWait,
    [switch]$NoOpen,
    [string]$KasImage = 'ghcr.io/siemens/kas/kas:5.5',
    [switch]$SkipDiskCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:DevImageAssetName = 'musething-dev-image-superbird-flashthing.zip'
$script:DevImageChecksumName = "$script:DevImageAssetName.sha256"

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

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
        [string[]]$Arguments = @(),
        [switch]$AllowFailure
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
    if ($code -ne 0 -and -not $AllowFailure) {
        throw "Command failed with exit code ${code}: $FilePath $($Arguments -join ' ')"
    }
    return $code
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

function Find-Node20 {
    $node = Find-Node
    if (-not $node) {
        return $null
    }
    $version = Invoke-Capture -FilePath $node -Arguments @('--version')
    if ($version.ExitCode -eq 0 -and $version.Output -match '^v?(\d+)\.') {
        if ([int]$Matches[1] -ge 20) {
            return $node
        }
    }
    return $null
}

function Find-Gh {
    $command = Get-Command gh.exe -ErrorAction SilentlyContinue
    if (-not $command) {
        $command = Get-Command gh -ErrorAction SilentlyContinue
    }
    if ($command) {
        return $command.Source
    }
    return $null
}

function Get-GhStatus {
    $gh = Find-Gh
    if (-not $gh) {
        return [pscustomobject]@{ Path = $null; Ready = $false; Output = 'gh was not found.' }
    }
    $auth = Invoke-Capture -FilePath $gh -Arguments @('auth', 'status')
    return [pscustomobject]@{ Path = $gh; Ready = ($auth.ExitCode -eq 0); Output = $auth.Output }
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
    if (${env:ProgramFiles}) {
        $candidates.Add((Join-Parts ${env:ProgramFiles} @('RedHat', 'Podman', 'podman.exe')))
    }
    if (${env:ProgramFiles(x86)}) {
        $candidates.Add((Join-Parts ${env:ProgramFiles(x86)} @('RedHat', 'Podman', 'podman.exe')))
    }
    if ($env:LOCALAPPDATA) {
        $candidates.Add((Join-Parts $env:LOCALAPPDATA @('Programs', 'Podman', 'podman.exe')))
    }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}

function Find-Git {
    $command = Get-Command git.exe -ErrorAction SilentlyContinue
    if (-not $command) {
        $command = Get-Command git -ErrorAction SilentlyContinue
    }
    if ($command) {
        return $command.Source
    }
    return $null
}

function Resolve-Method {
    param([string]$Requested)
    if ($Requested -ne 'auto') {
        return $Requested
    }
    if (Find-Podman) {
        return 'podman'
    }
    return 'github'
}

function Open-Url {
    param([string]$Url)
    if ($NoOpen) {
        Write-Host "Open this URL: $Url"
        return
    }
    try {
        Start-Process $Url | Out-Null
        Write-Host "Opened $Url"
    } catch {
        Write-Host "Open this URL: $Url"
    }
}

function Get-ImageList {
    param([string]$SetName)
    if ($SetName -eq 'dev') {
        return @('dev')
    }
    if ($SetName -eq 'prod') {
        return @('prod')
    }
    return @('dev', 'prod')
}

function Test-DiskSpace {
    param([string]$Path)
    if ($SkipDiskCheck) {
        Write-Host "Skipping disk space check (-SkipDiskCheck)."
        return
    }
    $qualifier = ''
    $free = $null
    try {
        $qualifier = Split-Path -Qualifier $Path -ErrorAction Stop
        $driveName = $qualifier.TrimEnd(':', '\', '/')
        $drive = Get-PSDrive -Name $driveName -ErrorAction Stop
        $free = $drive.Free
    } catch {
        Write-Warning "Could not read free disk space for $Path. Continuing without the disk check."
        return
    }
    if ($null -eq $free) {
        return
    }
    $freeGb = [math]::Round($free / 1GB, 1)
    Write-Host "Free disk on ${qualifier}: $freeGb GiB"
    if ($free -lt 50GB) {
        throw "Only $freeGb GiB free on $qualifier. A clean Yocto build needs about 50 GiB free. Free space, or use -Method github. Pass -SkipDiskCheck to override."
    }
}

function Get-PodmanRunArguments {
    param(
        [string]$RepoRoot,
        [string]$Image,
        [string]$SetName
    )
    # Run as root inside the container so kas writes through the bind mounts.
    # Do not add --userns=keep-id here: with keep-id, container root is not
    # mapped to the Windows Podman machine user and cannot write the repo.
    $arguments = @('run', '--rm', '--init', '--user=root', '--security-opt', 'label=disable')
    $arguments += @(
        '-v', "${RepoRoot}:/repo:rw",
        '-v', "${RepoRoot}:/work:rw",
        '-e', 'KAS_WORK_DIR=/work',
        '-e', 'KAS_CONTAINER_SCRIPT_VERSION=5.5',
        '-e', 'USER_ID=0',
        '-e', 'GROUP_ID=0',
        '--workdir', '/repo',
        $Image,
        'build'
    )
    if ($SetName -eq 'dev') {
        $arguments += @('--target', 'musething-dev-image')
    } elseif ($SetName -eq 'prod') {
        $arguments += @('--target', 'musething-prod-image')
    }
    $arguments += 'kas/musething.yml'
    return $arguments
}

function Show-PodmanPlan {
    param(
        [string]$RepoRoot,
        [string]$Image,
        [string]$SetName
    )
    $runArgs = @(Get-PodmanRunArguments -RepoRoot $RepoRoot -Image $Image -SetName $SetName)
    Write-Host "  podman pull $Image"
    Write-Host "  podman $($runArgs -join ' ')"
}

function Test-BuiltImages {
    param(
        [string]$RepoRoot,
        [string]$SetName
    )
    $images = @(Get-ImageList -SetName $SetName)
    $deploy = Join-Parts $RepoRoot @('build', 'tmp', 'deploy', 'images', 'superbird')
    $node = Find-Node20
    $checkScript = Join-Parts $RepoRoot @('scripts', 'check-flashable-zip.mjs')
    $results = @()

    foreach ($image in $images) {
        $name = "musething-$image-image-superbird-flashthing.zip"
        $zipPath = Join-Path $deploy $name
        if (-not (Test-Path -LiteralPath $zipPath -PathType Leaf)) {
            throw "The build finished, but $zipPath was not found. Check the build output above."
        }
        $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        [System.IO.File]::WriteAllText("$zipPath.sha256", "$hash  $name`n")
        if ($node -and (Test-Path -LiteralPath $checkScript -PathType Leaf)) {
            Write-Host "Checking ZIP metadata for $name..."
            $check = Invoke-Capture -FilePath $node -Arguments @($checkScript, $zipPath)
            if ($check.ExitCode -ne 0) {
                throw "Built ZIP failed the metadata check: $name`n$($check.Output)"
            }
            Write-Host "ZIP metadata check passed: $name" -ForegroundColor Green
        } else {
            Write-Host "Node.js 20 or newer not found; skipping optional ZIP metadata check."
        }
        $results += [pscustomobject]@{
            Name = $name
            Path = $zipPath
            Hash = $hash
        }
    }
    return $results
}

function Invoke-PodmanBuild {
    param([string]$RepoRoot)

    $podman = Find-Podman
    if (-not $podman) {
        throw "Podman was not found. Install Podman with .\scripts\setup-podman-runner.ps1, or use -Method github. You can also install Podman from https://podman.io/."
    }

    Write-Step "Checking Podman"
    Write-Host "Podman: $podman"
    Test-DiskSpace -Path $RepoRoot

    $info = Invoke-Capture -FilePath $podman -Arguments @('info')
    if ($info.ExitCode -ne 0) {
        if ($DryRun) {
            Write-Warning "Podman is not ready. Printing the build command. Start Podman before a real build."
        } else {
            Write-Host "Podman is not ready. Trying to start the Podman machine..."
            $null = Invoke-Visible -FilePath $podman -Arguments @('machine', 'start') -AllowFailure
            $info = Invoke-Capture -FilePath $podman -Arguments @('info')
            if ($info.ExitCode -ne 0) {
                throw "Podman is not ready. Start a Podman machine with 'podman machine init' and 'podman machine start', then try again. Podman said: $($info.Output)"
            }
        }
    }

    if ($DryRun) {
        Write-Step "Podman build plan for $ReleaseSet"
        Show-PodmanPlan -RepoRoot $RepoRoot -Image $KasImage -SetName $ReleaseSet
        Write-Host "Dry run: no image was pulled and no build was started."
        return
    }

    Write-Step "Pulling $KasImage"
    $pullCode = Invoke-Visible -FilePath $podman -Arguments @('pull', $KasImage) -AllowFailure
    if ($pullCode -ne 0) {
        throw "Podman could not pull $KasImage. Check the network connection and try again."
    }

    Write-Step "Building $ReleaseSet with kas in Podman"
    $runArgs = @(Get-PodmanRunArguments -RepoRoot $RepoRoot -Image $KasImage -SetName $ReleaseSet)
    Write-Host "The build writes to $([System.IO.Path]::Combine($RepoRoot, 'build')). It can take hours and download many gigabytes."
    $buildCode = Invoke-Visible -FilePath $podman -Arguments $runArgs -AllowFailure
    if ($buildCode -ne 0) {
        throw "The Podman kas build failed with exit code $buildCode. Review the bitbake errors above. Run 'podman machine start' if the machine stopped, and check free disk space."
    }

    Write-Step "Checking build output"
    $built = @(Test-BuiltImages -RepoRoot $RepoRoot -SetName $ReleaseSet)
    Write-Host ""
    foreach ($item in $built) {
        Write-Host "Built ZIP: $($item.Path)" -ForegroundColor Green
        Write-Host "SHA-256:   $($item.Hash)"
    }
    Write-Host ""
    Write-Host "Next steps:"
    $first = $built[0].Path
    Write-Host "  Browser flasher: powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1 -ZipPath `"$first`""
    Write-Host "  CLI flasher:     powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1 -ZipPath `"$first`""
}

function Get-CurrentBranch {
    param([string]$RepoRoot)
    $git = Find-Git
    if (-not $git) {
        return ''
    }
    $result = Invoke-Capture -FilePath $git -Arguments @('-C', $RepoRoot, 'rev-parse', '--abbrev-ref', 'HEAD')
    if ($result.ExitCode -ne 0) {
        return ''
    }
    $branch = $result.Output.Trim()
    if ($branch -eq 'HEAD') {
        return ''
    }
    return $branch
}

function Resolve-GitHubRepo {
    param(
        [string]$Requested,
        [string]$RepoRoot
    )
    $value = $Requested
    if (-not $value) {
        $git = Find-Git
        if ($git) {
            $result = Invoke-Capture -FilePath $git -Arguments @('-C', $RepoRoot, 'remote', 'get-url', 'origin')
            if ($result.ExitCode -eq 0 -and $result.Output) {
                $value = ($result.Output -split "`n")[0].Trim()
            }
        }
    }
    if (-not $value) {
        $gh = Find-Gh
        if ($gh) {
            $result = Invoke-Capture -FilePath $gh -Arguments @('repo', 'view', '--json', 'nameWithOwner', '-q', '.nameWithOwner')
            if ($result.ExitCode -eq 0 -and $result.Output) {
                $value = $result.Output.Trim()
            }
        }
    }
    if (-not $value) {
        throw "Could not find the GitHub repository from git remote origin or gh. Pass -Repo owner/name."
    }
    if ($value -match 'github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$') {
        $value = "$($Matches[1])/$($Matches[2])"
    }
    $value = $value.Trim().TrimEnd('/')
    if ($value.EndsWith('.git')) {
        $value = $value.Substring(0, $value.Length - 4)
    }
    if ($value -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
        throw "Invalid GitHub repository '$value'. Pass -Repo owner/name."
    }
    return $value
}

function Get-DefaultBranch {
    param(
        [string]$GhPath,
        [string]$GitHubRepo
    )
    $result = Invoke-Capture -FilePath $GhPath -Arguments @('repo', 'view', $GitHubRepo, '--json', 'defaultBranchRef', '--jq', '.defaultBranchRef.name')
    if ($result.ExitCode -eq 0 -and $result.Output) {
        return $result.Output.Trim()
    }
    return 'main'
}

function Show-GitHubWorkflowPage {
    param(
        [string]$GitHubRepo,
        [string]$Branch,
        [string]$ReleaseTag,
        [string]$SetName,
        [string]$Reason
    )
    if ($Reason) {
        Write-Host $Reason
    }
    $url = "https://github.com/$GitHubRepo/actions/workflows/dev-image-release.yml"
    Write-Host ""
    Write-Host "Start the build in GitHub Actions:"
    Write-Host "  1. Open $url"
    Write-Host "  2. Select branch/ref: $Branch"
    Write-Host "  3. Click Run workflow and enter:"
    Write-Host "       tag: $ReleaseTag"
    Write-Host "       release_set: $SetName"
    $pre = $Prerelease.ToString().ToLowerInvariant()
    $dry = $DryRun.IsPresent.ToString().ToLowerInvariant()
    $clean = $CleanBuild.IsPresent.ToString().ToLowerInvariant()
    $hw = $HardwareVerified.IsPresent.ToString().ToLowerInvariant()
    Write-Host "       prerelease: $pre"
    Write-Host "       dry_run: $dry"
    Write-Host "       clean_build: $clean"
    Write-Host "       hardware_verified: $hw"
    if ($HardwareEvidenceUrl) {
        Write-Host "       hardware_evidence_url: $HardwareEvidenceUrl"
    }
    Write-Host "  4. Wait for the workflow, then download the ZIP from Releases."
    Write-Host "  The workflow file must exist on $Branch in GitHub. Commit and push it first if needed."
    Write-Host "  Releases: https://github.com/$GitHubRepo/releases"
    Write-Host ""
    Open-Url -Url $url
}

function Get-DispatchRunIds {
    param(
        [string]$GhPath,
        [string]$GitHubRepo
    )
    $listArgs = @(
        'run', 'list',
        '--repo', $GitHubRepo,
        '--workflow', 'dev-image-release.yml',
        '--event', 'workflow_dispatch',
        '--limit', '20',
        '--json', 'databaseId'
    )
    $result = Invoke-Capture -FilePath $GhPath -Arguments $listArgs
    if ($result.ExitCode -ne 0 -or -not $result.Output) {
        return [pscustomobject]@{ Success = $false; Ids = @() }
    }
    try {
        $ids = @()
        foreach ($run in @($result.Output | ConvertFrom-Json)) {
            $id = Get-ObjectValue $run 'databaseId'
            if ($null -ne $id) {
                $ids += [string]$id
            }
        }
        return [pscustomobject]@{ Success = $true; Ids = $ids }
    } catch {
        return [pscustomobject]@{ Success = $false; Ids = @() }
    }
}

function Wait-DispatchedRun {
    param(
        [string]$GhPath,
        [string]$GitHubRepo,
        [datetime]$Since,
        [string[]]$ExistingRunIds = $null
    )
    $listArgs = @(
        'run', 'list',
        '--repo', $GitHubRepo,
        '--workflow', 'dev-image-release.yml',
        '--event', 'workflow_dispatch',
        '--limit', '20',
        '--json', 'databaseId,status,conclusion,url,createdAt,event,headBranch'
    )
    $existingKnown = ($null -ne $ExistingRunIds)
    $existingSet = @{}
    if ($existingKnown) {
        foreach ($id in @($ExistingRunIds)) {
            $existingSet[[string]$id] = $true
        }
    }
    $cutoff = $Since.ToUniversalTime().AddSeconds(-120)
    for ($attempt = 0; $attempt -lt 12; $attempt += 1) {
        if ($attempt -gt 0) {
            Start-Sleep -Seconds 5
        }
        $result = Invoke-Capture -FilePath $GhPath -Arguments $listArgs
        if ($result.ExitCode -ne 0 -or -not $result.Output) {
            continue
        }
        $runs = @()
        try {
            $runs = @($result.Output | ConvertFrom-Json)
        } catch {
            continue
        }
        foreach ($run in $runs) {
            $id = Get-ObjectValue $run 'databaseId'
            if ($null -eq $id) {
                continue
            }
            if ($existingKnown) {
                if ($existingSet.ContainsKey([string]$id)) {
                    continue
                }
            } else {
                # Fallback when the pre-dispatch run list could not be read.
                $createdText = Get-ObjectValue $run 'createdAt'
                if (-not $createdText) {
                    continue
                }
                $created = [datetime]::MinValue
                try {
                    $created = [datetime]::Parse($createdText).ToUniversalTime()
                } catch {
                    continue
                }
                if ($created -lt $cutoff) {
                    continue
                }
            }
            $event = Get-ObjectValue $run 'event'
            if ($event -and $event -ne 'workflow_dispatch') {
                continue
            }
            return $run
        }
    }
    return $null
}

function Get-DownloadedImages {
    param(
        [string]$Directory,
        [string]$SetName
    )
    $images = @(Get-ImageList -SetName $SetName)
    $results = @()
    foreach ($image in $images) {
        $name = "musething-$image-image-superbird-flashthing.zip"
        $zipPath = Join-Path $Directory $name
        if (-not (Test-Path -LiteralPath $zipPath -PathType Leaf)) {
            $found = @(Get-ChildItem -LiteralPath $Directory -Recurse -Filter $name -ErrorAction SilentlyContinue | Select-Object -First 1)
            if ($found.Count -eq 0) {
                throw "The download did not include $name in $Directory."
            }
            $zipPath = $found[0].FullName
        }
        $hash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        $checksumPath = "$zipPath.sha256"
        if (Test-Path -LiteralPath $checksumPath -PathType Leaf) {
            $content = Get-Content -LiteralPath $checksumPath -Raw
            if ($content -and $content -match '(?im)^\s*([0-9a-fA-F]{64})\b') {
                $expected = $Matches[1].ToLowerInvariant()
                if ($expected -ne $hash) {
                    throw "The downloaded ZIP SHA-256 does not match $checksumPath. Download it again."
                }
            }
        }
        $results += [pscustomobject]@{
            Name = $name
            Path = $zipPath
            Hash = $hash
        }
    }
    return $results
}

function Get-DownloadDirectory {
    param(
        [string]$RequestedPath,
        [string]$RepoRoot
    )
    if ($RequestedPath) {
        return [System.IO.Path]::GetFullPath($RequestedPath)
    }
    if ($env:USERPROFILE) {
        return [System.IO.Path]::GetFullPath((Join-Parts (Join-Path $env:USERPROFILE 'Downloads') @('musething')))
    }
    if ($env:HOME) {
        return [System.IO.Path]::GetFullPath((Join-Parts (Join-Path $env:HOME 'Downloads') @('musething')))
    }
    return [System.IO.Path]::GetFullPath((Join-Path $RepoRoot 'downloads'))
}

function Get-LatestDevRelease {
    param([string]$GitHubRepo)

    $headers = @{
        Accept = 'application/vnd.github+json'
        'User-Agent' = 'musething-build-windows'
    }
    $token = $env:GITHUB_TOKEN
    if (-not $token) {
        $token = $env:GH_TOKEN
    }
    if ($token) {
        $headers['Authorization'] = "Bearer $token"
    }

    $apiUrl = "https://api.github.com/repos/$GitHubRepo/releases?per_page=100"
    $oldProgress = $ProgressPreference
    try {
        $ProgressPreference = 'SilentlyContinue'
        $rawResponse = Invoke-RestMethod -Uri $apiUrl -Headers $headers -UseBasicParsing -TimeoutSec 60 -ErrorAction Stop
    } catch {
        throw "GitHub Releases API request failed for ${GitHubRepo} (is the repository public?): $($_.Exception.Message)"
    } finally {
        $ProgressPreference = $oldProgress
    }

    $releases = @($rawResponse | ForEach-Object { $_ })
    $newest = $null
    foreach ($release in $releases) {
        if ($null -eq $release -or (Get-ObjectValue $release 'draft') -eq $true) {
            continue
        }
        $assets = Get-ObjectValue $release 'assets'
        if ($null -eq $assets) {
            continue
        }
        $zipAsset = $null
        $shaAsset = $null
        foreach ($asset in @($assets)) {
            if ($null -eq $asset) {
                continue
            }
            $name = Get-ObjectValue $asset 'name'
            if ($name -eq $script:DevImageAssetName) {
                $zipAsset = $asset
            } elseif ($name -eq $script:DevImageChecksumName) {
                $shaAsset = $asset
            }
        }
        if ($null -eq $zipAsset -or $null -eq $shaAsset) {
            continue
        }

        $createdAt = [datetime]::MinValue
        $createdText = Get-ObjectValue $release 'created_at'
        if ($createdText) {
            try {
                $createdAt = [datetime]::Parse($createdText, [System.Globalization.CultureInfo]::InvariantCulture).ToUniversalTime()
            } catch {
                $createdAt = [datetime]::MinValue
            }
        }
        if ($null -eq $newest -or $createdAt -gt $newest.CreatedAt) {
            $newest = [pscustomobject]@{
                Tag = Get-ObjectValue $release 'tag_name'
                PageUrl = Get-ObjectValue $release 'html_url'
                ZipUrl = Get-ObjectValue $zipAsset 'browser_download_url'
                ShaUrl = Get-ObjectValue $shaAsset 'browser_download_url'
                CreatedAt = $createdAt
            }
        }
    }
    if ($null -eq $newest) {
        return $null
    }

    if (-not $newest.Tag -or -not $newest.ZipUrl -or -not $newest.ShaUrl) {
        throw "The latest dev image release is missing its tag or download URLs."
    }
    foreach ($url in @($newest.ZipUrl, $newest.ShaUrl)) {
        try {
            $parsed = [uri][string]$url
        } catch {
            throw "The GitHub release download URL is not valid."
        }
        if (-not $parsed.IsAbsoluteUri -or $parsed.Scheme -ne 'https') {
            throw "The GitHub release download URL must use https://."
        }
    }
    if (-not $newest.PageUrl) {
        $newest.PageUrl = "https://github.com/$GitHubRepo/releases"
    }
    return $newest
}

function Save-ReleaseFile {
    param(
        [string]$Uri,
        [string]$Destination
    )
    $oldProgress = $ProgressPreference
    try {
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -Uri $Uri -OutFile $Destination -UseBasicParsing -Headers @{ 'User-Agent' = 'musething-build-windows' } -TimeoutSec 1800 -ErrorAction Stop | Out-Null
    } finally {
        $ProgressPreference = $oldProgress
    }
}

function Save-LatestDevRelease {
    param(
        [string]$GitHubRepo,
        [string]$DownloadPath
    )

    $release = Get-LatestDevRelease -GitHubRepo $GitHubRepo
    if ($null -eq $release) {
        throw "No published release with $($script:DevImageAssetName) and its .sha256 file was found for $GitHubRepo."
    }

    $zipName = $script:DevImageAssetName
    $shaName = $script:DevImageChecksumName
    $zipPath = Join-Path $DownloadPath $zipName
    $shaPath = Join-Path $DownloadPath $shaName
    $zipPart = "$zipPath.part"
    $shaPart = "$shaPath.part"
    New-Item -ItemType Directory -Path $DownloadPath -Force | Out-Null

    Write-Host "Latest dev release: $($release.Tag)"
    Write-Host "Downloading checksum and ZIP from GitHub Releases..."
    try {
        Save-ReleaseFile -Uri $release.ShaUrl -Destination $shaPart
        $content = Get-Content -LiteralPath $shaPart -Raw
        if (-not $content -or $content -notmatch '(?im)^\s*([0-9a-fA-F]{64})\b') {
            throw "The downloaded $shaName file does not contain a SHA-256 value."
        }
        $expected = $Matches[1].ToLowerInvariant()

        Save-ReleaseFile -Uri $release.ZipUrl -Destination $zipPart
        $actual = (Get-FileHash -LiteralPath $zipPart -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) {
            throw "The downloaded ZIP SHA-256 does not match the downloaded .sha256 file."
        }

        [System.IO.File]::Copy($shaPart, $shaPath, $true)
        [System.IO.File]::Copy($zipPart, $zipPath, $true)
        return [pscustomobject]@{
            Tag = $release.Tag
            PageUrl = $release.PageUrl
            ZipPath = $zipPath
            ShaPath = $shaPath
            Sha256 = $actual
        }
    } finally {
        foreach ($part in @($zipPart, $shaPart)) {
            if (Test-Path -LiteralPath $part -PathType Leaf) {
                Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

function Show-ReleaseDownloadResult {
    param($Result)

    Write-Host ""
    Write-Host "Downloaded the latest dev image from GitHub Releases:" -ForegroundColor Green
    Write-Host "  Release:       $($Result.Tag)"
    Write-Host "  Release page:  $($Result.PageUrl)"
    Write-Host "  ZIP:           $($Result.ZipPath)"
    Write-Host "  Checksum file: $($Result.ShaPath)"
    Write-Host "  SHA-256:       $($Result.Sha256)"
    Write-Host ""
    Write-Host "The ZIP SHA-256 matches the downloaded .sha256 file."
    Write-Host "Next steps:"
    Write-Host "  Browser flasher: powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1 -ZipPath `"$($Result.ZipPath)`""
    Write-Host "  CLI flasher:     powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1 -ZipPath `"$($Result.ZipPath)`""
}

function Invoke-GitHubBuild {
    param(
        [string]$RepoRoot,
        [string]$ReleaseTag,
        [string]$GitHubRepo,
        [string]$Branch
    )

    $ghStatus = Get-GhStatus
    if (-not $ghStatus.Ready) {
        if (-not $ghStatus.Path) {
            Write-Host "GitHub CLI (gh) was not found. Trying GitHub Releases directly instead."
        } else {
            Write-Host "GitHub CLI is not logged in. Trying GitHub Releases directly instead."
        }
        if ($ReleaseSet -ne 'dev') {
            Write-Host "The release download fallback gets the latest dev image only."
        }
        $fallbackDownloads = Get-DownloadDirectory -RequestedPath $DownloadDir -RepoRoot $RepoRoot
        try {
            $releaseResult = Save-LatestDevRelease -GitHubRepo $GitHubRepo -DownloadPath $fallbackDownloads
            Show-ReleaseDownloadResult -Result $releaseResult
            return
        } catch {
            Write-Warning "Could not download the latest dev image: $($_.Exception.Message)"
            $reason = "Downloading from GitHub Releases failed. Use the workflow page to build an image, or download a ZIP manually from https://github.com/$GitHubRepo/releases."
            Show-GitHubWorkflowPage -GitHubRepo $GitHubRepo -Branch $Branch -ReleaseTag $ReleaseTag -SetName $ReleaseSet -Reason $reason
            return
        }
    }

    $gh = $ghStatus.Path
    if (-not $Branch) {
        $Branch = Get-DefaultBranch -GhPath $gh -GitHubRepo $GitHubRepo
    }

    $git = Find-Git
    if ($git) {
        $status = Invoke-Capture -FilePath $git -Arguments @('-C', $RepoRoot, 'status', '--porcelain', '--', '.github/workflows/dev-image-release.yml')
        if ($status.ExitCode -eq 0 -and $status.Output) {
            Write-Warning "The workflow file has uncommitted changes. GitHub Actions runs the workflow already pushed to $Branch. Commit and push first to use local changes."
        }
    }

    $pre = $Prerelease.ToString().ToLowerInvariant()
    $dry = $DryRun.IsPresent.ToString().ToLowerInvariant()
    $clean = $CleanBuild.IsPresent.ToString().ToLowerInvariant()
    $hw = $HardwareVerified.IsPresent.ToString().ToLowerInvariant()

    $dispatchArgs = @(
        'workflow', 'run', 'dev-image-release.yml',
        '--repo', $GitHubRepo,
        '--ref', $Branch,
        '-f', "tag=$ReleaseTag",
        '-f', "prerelease=$pre",
        '-f', "release_set=$ReleaseSet",
        '-f', "dry_run=$dry",
        '-f', "clean_build=$clean",
        '-f', "hardware_verified=$hw"
    )
    if ($HardwareEvidenceUrl) {
        $dispatchArgs += @('-f', "hardware_evidence_url=$HardwareEvidenceUrl")
    }

    $existing = Get-DispatchRunIds -GhPath $gh -GitHubRepo $GitHubRepo
    $existingRunIds = $null
    if ($existing.Success) {
        $existingRunIds = @($existing.Ids)
    }

    Write-Step "Dispatching GitHub Actions workflow"
    Write-Host "Repository: $GitHubRepo"
    Write-Host "Ref:        $Branch"
    Write-Host "Tag:        $ReleaseTag"
    Write-Host "Release set: $ReleaseSet"
    $dispatchStart = Get-Date
    $dispatch = Invoke-Capture -FilePath $gh -Arguments $dispatchArgs
    if ($dispatch.ExitCode -ne 0) {
        throw "GitHub Actions could not start the workflow.`n$($dispatch.Output)`nThe workflow file and workflow_dispatch trigger must exist on $Branch in GitHub. Commit and push the branch, or pass -Ref main."
    }
    Write-Host "Workflow dispatched."

    if ($NoWait) {
        Write-Host "Run page: https://github.com/$GitHubRepo/actions/workflows/dev-image-release.yml"
        return
    }

    Write-Step "Waiting for the workflow run to appear"
    $run = Wait-DispatchedRun -GhPath $gh -GitHubRepo $GitHubRepo -Since $dispatchStart -ExistingRunIds $existingRunIds
    if ($null -eq $run) {
        Write-Warning "The workflow was dispatched, but the new run was not listed within 60 seconds. Open https://github.com/$GitHubRepo/actions/workflows/dev-image-release.yml to check it."
        return
    }
    $runId = Get-ObjectValue $run 'databaseId'
    $runUrl = Get-ObjectValue $run 'url'
    Write-Host "Run: $runUrl"
    Write-Host "Run ID: $runId"

    Write-Step "Waiting for the build to finish"
    Write-Host "This can take hours on a clean build. Press Ctrl+C to stop watching; the workflow keeps running on GitHub."
    $watchCode = Invoke-Visible -FilePath $gh -Arguments @('run', 'watch', "$runId", '--repo', $GitHubRepo, '--exit-status') -AllowFailure
    if ($watchCode -ne 0) {
        throw "The workflow run did not succeed (watch exit code $watchCode). Open $runUrl. For failed logs run: gh run view $runId --repo $GitHubRepo --log-failed"
    }

    $downloadPath = Get-DownloadDirectory -RequestedPath $DownloadDir -RepoRoot $RepoRoot
    New-Item -ItemType Directory -Path $downloadPath -Force | Out-Null

    Write-Step "Downloading flashable files"
    if ($DryRun) {
        Write-Host "Downloading workflow artifact release-files (dry run; no release was published)."
        $downloadArgs = @('run', 'download', "$runId", '--repo', $GitHubRepo, '--name', 'release-files', '--dir', $downloadPath)
    } else {
        $downloadArgs = @('release', 'download', $ReleaseTag, '--repo', $GitHubRepo, '--dir', $downloadPath, '--clobber')
        foreach ($image in @(Get-ImageList -SetName $ReleaseSet)) {
            $asset = "musething-$image-image-superbird-flashthing.zip"
            $downloadArgs += @('--pattern', $asset, '--pattern', "$asset.sha256")
        }
    }
    $download = Invoke-Capture -FilePath $gh -Arguments $downloadArgs
    if ($download.ExitCode -ne 0) {
        if ($DryRun) {
            throw "Could not download the release-files artifact for run $runId. Open $runUrl and download the artifact from the page.`n$($download.Output)"
        }
        throw "Could not download release assets for $ReleaseTag. Open https://github.com/$GitHubRepo/releases and download the ZIP and .sha256 file.`n$($download.Output)"
    }

    $downloaded = @(Get-DownloadedImages -Directory $downloadPath -SetName $ReleaseSet)
    Write-Host ""
    foreach ($item in $downloaded) {
        Write-Host "Downloaded ZIP: $($item.Path)" -ForegroundColor Green
        Write-Host "SHA-256:        $($item.Hash)"
    }
    Write-Host ""
    Write-Host "Next steps:"
    $first = $downloaded[0].Path
    Write-Host "  Browser flasher: powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1 -ZipPath `"$first`""
    Write-Host "  CLI flasher:     powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1 -ZipPath `"$first`""
}

try {
    $repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
    if (-not (Test-Path -LiteralPath (Join-Parts $repoRoot @('kas', 'musething.yml')) -PathType Leaf)) {
        throw "kas/musething.yml was not found under $repoRoot. Run this script from the repository scripts folder."
    }

    if ($HardwareVerified -and -not $HardwareEvidenceUrl.StartsWith('https://')) {
        throw "HardwareVerified needs -HardwareEvidenceUrl with an https:// link."
    }
    if ($HardwareEvidenceUrl -and -not $HardwareEvidenceUrl.StartsWith('https://')) {
        throw "-HardwareEvidenceUrl must use https://."
    }

    if (-not $Tag) {
        $prefix = 'dev-image'
        if ($ReleaseSet -eq 'prod') {
            $prefix = 'prod-image'
        } elseif ($ReleaseSet -eq 'all') {
            $prefix = 'muse-thing'
        }
        $Tag = "$prefix-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
    }
    if ($Tag -notmatch '^[A-Za-z0-9._/-]+$') {
        throw "Invalid release tag '$Tag'. Use letters, digits, dot, dash, slash, or underscore."
    }

    $selectedMethod = Resolve-Method -Requested $Method

    if ($selectedMethod -eq 'podman') {
        Write-Host "Muse Thing Windows build"
        Write-Host "Method: podman (direct kas container, no nested containers)"
        Write-Host "Target: $ReleaseSet"
        Invoke-PodmanBuild -RepoRoot $repoRoot
    } else {
        $gitHubRepo = Resolve-GitHubRepo -Requested $Repo -RepoRoot $repoRoot
        $branch = $Ref
        if (-not $branch) {
            $branch = Get-CurrentBranch -RepoRoot $repoRoot
        }
        if (-not $branch) {
            $gh = Find-Gh
            if ($gh) {
                $branch = Get-DefaultBranch -GhPath $gh -GitHubRepo $gitHubRepo
            } else {
                $branch = 'main'
            }
        }
        Write-Host "Muse Thing Windows build"
        Write-Host "Method: github (GitHub Actions workflow dev-image-release.yml)"
        Write-Host "Target: $ReleaseSet"
        Invoke-GitHubBuild -RepoRoot $repoRoot -ReleaseTag $Tag -GitHubRepo $gitHubRepo -Branch $branch
    }
} catch {
    Write-Host ""
    Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
