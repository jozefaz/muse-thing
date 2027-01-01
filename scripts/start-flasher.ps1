#requires -Version 5.1
<#
.SYNOPSIS
Starts the Muse Thing web flasher on localhost and opens it in Chrome or Edge.

.DESCRIPTION
Run this on the Windows laptop with the Car Thing connected. The script:
  1. Checks for a Car Thing in maskrom mode (USB ID 1b8e:c003).
  2. Starts a local static server for docs/ and serves the flasher page at
     http://localhost:<port>/flasher/.
  3. Opens the page in desktop Chrome or Edge.
  4. Keeps serving until you press Ctrl+C.

It uses Node.js with scripts/serve-flasher.mjs when Node.js is installed. When
Node.js is missing, it uses a built-in PowerShell server. Nothing outside
docs/ is served, and the server listens on 127.0.0.1 only.

The browser page does the actual USB flashing with WebUSB. Select a local
musething dev image ZIP in the page, check the checksum, put the Car Thing in
maskrom mode (hold presets 1 and 4 while plugging in USB), and click
Flash Car Thing.

.PARAMETER Port
Local port to listen on. Defaults to 8000.

.PARAMETER Server
Server to use: auto (Node.js if installed, else PowerShell), node, or
powershell. Defaults to auto.

.PARAMETER NoOpen
Do not open a browser. Print the URL instead.

.PARAMETER ZipPath
Optional dev image ZIP to report with its SHA-256 before serving. The browser
cannot read a local path directly, so you still select this ZIP in the page.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1 -Port 8010 -ZipPath .\build\tmp\deploy\images\superbird\musething-dev-image-superbird-flashthing.zip

.NOTES
WebUSB needs desktop Chrome or Edge on localhost or HTTPS. On Windows you may
need the Terbium USB driver for the Car Thing. The script cannot confirm that
the flash completed; watch the page until it says Flash complete.
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [ValidateSet('auto', 'node', 'powershell')]
    [string]$Server = 'auto',
    [switch]$NoOpen,
    [string]$ZipPath = ''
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

function Test-PortAvailable {
    param([int]$PortNumber)
    $listener = $null
    try {
        $listener = New-Object System.Net.Sockets.TcpListener -ArgumentList ([System.Net.IPAddress]::Loopback), $PortNumber
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) {
            $listener.Stop()
        }
    }
}

function Test-FlasherUrl {
    param([string]$Url)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Show-DeviceStatus {
    $pnp = Get-Command Get-PnpDevice -ErrorAction SilentlyContinue
    if (-not $pnp) {
        if ($env:OS -eq 'Windows_NT') {
            Write-Host "Could not run Get-PnpDevice to check for the Car Thing." -ForegroundColor Yellow
        } else {
            Write-Host "Car Thing USB check is only available on Windows." -ForegroundColor DarkGray
        }
        return
    }

    $devices = @()
    try {
        $devices = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object {
            $_.InstanceId -like '*VID_1B8E&PID_C003*'
        })
    } catch {
        $devices = @()
    }

    if ($devices.Count -gt 0) {
        Write-Host "Car Thing found in maskrom mode (1b8e:c003)." -ForegroundColor Green
    } else {
        Write-Host "Car Thing maskrom device (1b8e:c003) is not connected yet." -ForegroundColor Yellow
        Write-Host "Unplug the Car Thing, hold presets 1 and 4, plug USB back in, then release them."
        Write-Host "You can do this while the flasher page is open."
    }
}

function Show-ImageHint {
    param([string]$RepoRoot)

    if ($ZipPath) {
        if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) {
            throw "Image ZIP not found: $ZipPath"
        }
        $resolved = (Resolve-Path -LiteralPath $ZipPath).Path
        $hash = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash.ToLowerInvariant()
        Write-Host ""
        Write-Host "Selected image ZIP for reference:"
        Write-Host "  $resolved"
        Write-Host "  SHA-256: $hash"
        Write-Host "Select this same file in the browser page with Select image ZIP."
        return
    }

    $candidates = New-Object System.Collections.Generic.List[string]
    $deploy = Join-Parts $RepoRoot @('build', 'tmp', 'deploy', 'images', 'superbird')
    $candidates.Add((Join-Path $deploy 'musething-dev-image-superbird-flashthing.zip'))
    $candidates.Add((Join-Path $deploy 'musething-prod-image-superbird-flashthing.zip'))
    $release = Join-Path $RepoRoot 'release'
    $candidates.Add((Join-Path $release 'musething-dev-image-superbird-flashthing.zip'))
    if ($env:USERPROFILE) {
        $downloads = Join-Path $env:USERPROFILE 'Downloads'
        $candidates.Add((Join-Path $downloads 'musething-dev-image-superbird-flashthing.zip'))
        $candidates.Add((Join-Parts $downloads @('musething', 'musething-dev-image-superbird-flashthing.zip')))
    }

    $found = New-Object System.Collections.Generic.List[string]
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $resolved = (Resolve-Path -LiteralPath $candidate).Path
            if (-not $found.Contains($resolved)) {
                $found.Add($resolved)
            }
        }
    }

    Write-Host ""
    if ($found.Count -gt 0) {
        Write-Host "Found image ZIP(s):"
        foreach ($item in $found) {
            Write-Host "  $item"
        }
        Write-Host "Select one of these in the browser page with Select image ZIP."
    } else {
        Write-Host "No local flashable ZIP found in build output, release, or Downloads."
        Write-Host "Build one with .\scripts\build-windows.ps1, or download a release ZIP, then choose it in the page."
    }
}

function Open-FlasherBrowser {
    param([string]$Url)

    if ($NoOpen) {
        Write-Host ""
        Write-Host "Open this URL in desktop Chrome or Edge:"
        Write-Host "  $Url"
        return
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
    foreach ($name in @('chrome.exe', 'msedge.exe')) {
        $command = Get-Command $name -ErrorAction SilentlyContinue
        if ($command) {
            $candidates.Add($command.Source)
        }
    }

    $browser = $null
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            $browser = $candidate
            break
        }
    }

    if ($browser) {
        Write-Host ""
        Write-Host "Opening $Url in $([System.IO.Path]::GetFileName($browser))..."
        Start-Process -FilePath $browser -ArgumentList @($Url) | Out-Null
    } else {
        Write-Warning "Chrome or Edge was not found. Opening the default browser. WebUSB needs desktop Chrome or Edge."
        try {
            Start-Process $Url | Out-Null
        } catch {
            Write-Host "Open this URL in desktop Chrome or Edge: $Url"
        }
    }
}

function Start-NodeFlasherServer {
    param(
        [string]$NodePath,
        [string]$RepoRoot,
        [int]$PortNumber
    )

    $scriptPath = Join-Parts $RepoRoot @('scripts', 'serve-flasher.mjs')
    $docsDir = Join-Path $RepoRoot 'docs'
    $arguments = @(
        ('"' + $scriptPath + '"'),
        '--port', "$PortNumber",
        '--root', ('"' + $docsDir + '"')
    )
    try {
        $process = Start-Process -FilePath $NodePath -ArgumentList $arguments -PassThru -NoNewWindow
    } catch {
        throw "Could not start Node.js. Use -Server powershell or install Node.js. $($_.Exception.Message)"
    }

    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt += 1) {
        if ($process.HasExited) {
            throw "The Node.js flasher server exited with code $($process.ExitCode). Try -Server powershell or another -Port."
        }
        if (Test-FlasherUrl "http://127.0.0.1:$PortNumber/flasher/") {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) {
        if (-not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
        throw "The Node.js flasher server did not start on port $PortNumber. Try another -Port or -Server powershell."
    }
    return $process
}

function Get-FlasherContentType {
    param([string]$FilePath)
    $extension = [System.IO.Path]::GetExtension($FilePath).ToLowerInvariant()
    switch ($extension) {
        '.html' { return 'text/html; charset=utf-8' }
        '.htm' { return 'text/html; charset=utf-8' }
        '.js' { return 'text/javascript; charset=utf-8' }
        '.mjs' { return 'text/javascript; charset=utf-8' }
        '.css' { return 'text/css; charset=utf-8' }
        '.json' { return 'application/json; charset=utf-8' }
        '.map' { return 'application/json; charset=utf-8' }
        '.svg' { return 'image/svg+xml' }
        '.wasm' { return 'application/wasm' }
        '.png' { return 'image/png' }
        '.jpg' { return 'image/jpeg' }
        '.jpeg' { return 'image/jpeg' }
        '.gif' { return 'image/gif' }
        '.webp' { return 'image/webp' }
        '.ico' { return 'image/x-icon' }
        '.woff' { return 'font/woff' }
        '.woff2' { return 'font/woff2' }
        '.txt' { return 'text/plain; charset=utf-8' }
        '.md' { return 'text/markdown; charset=utf-8' }
        default {
            if ([System.IO.Path]::GetFileName($FilePath).ToLowerInvariant() -eq 'license') {
                return 'text/plain; charset=utf-8'
            }
            return 'application/octet-stream'
        }
    }
}

function Send-FlasherResponse {
    param(
        [System.Net.Sockets.NetworkStream]$Stream,
        [int]$StatusCode,
        [string]$Reason,
        [string]$ContentType,
        [byte[]]$Body,
        [hashtable]$ExtraHeaders = @{},
        [bool]$HeadOnly = $false
    )

    if ($null -eq $Body) {
        $Body = [byte[]]@()
    }
    $builder = New-Object System.Text.StringBuilder
    [void]$builder.Append("HTTP/1.1 $StatusCode $Reason`r`n")
    [void]$builder.Append("Content-Type: $ContentType`r`n")
    [void]$builder.Append("Content-Length: $($Body.Length)`r`n")
    [void]$builder.Append("Cache-Control: no-store`r`n")
    [void]$builder.Append("X-Content-Type-Options: nosniff`r`n")
    [void]$builder.Append("Connection: close`r`n")
    foreach ($key in $ExtraHeaders.Keys) {
        [void]$builder.Append("${key}: $($ExtraHeaders[$key])`r`n")
    }
    [void]$builder.Append("`r`n")
    $headerBytes = [System.Text.Encoding]::ASCII.GetBytes($builder.ToString())
    $Stream.Write($headerBytes, 0, $headerBytes.Length)
    if (-not $HeadOnly -and $Body.Length -gt 0) {
        $Stream.Write($Body, 0, $Body.Length)
    }
    $Stream.Flush()
}

function Send-FlasherText {
    param(
        [System.Net.Sockets.NetworkStream]$Stream,
        [int]$StatusCode,
        [string]$Reason,
        [string]$Message,
        [hashtable]$ExtraHeaders = @{},
        [bool]$HeadOnly = $false
    )
    $body = [System.Text.Encoding]::UTF8.GetBytes($Message + "`n")
    Send-FlasherResponse -Stream $Stream -StatusCode $StatusCode -Reason $Reason -ContentType 'text/plain; charset=utf-8' -Body $body -ExtraHeaders $ExtraHeaders -HeadOnly $HeadOnly
}

function Test-PathInsideRoot {
    param(
        [string]$RootFull,
        [string]$CandidateFull,
        [System.StringComparison]$Comparison
    )
    $trimmedRoot = $RootFull.TrimEnd([char[]]@('\', '/'))
    $prefix = $trimmedRoot + [System.IO.Path]::DirectorySeparatorChar
    if (-not $CandidateFull.StartsWith($prefix, $Comparison)) {
        return $false
    }
    $relative = $CandidateFull.Substring($prefix.Length)
    $current = $trimmedRoot
    $parts = $relative.Split([char[]]@('\', '/'), [System.StringSplitOptions]::RemoveEmptyEntries)
    foreach ($part in $parts) {
        $current = Join-Path $current $part
        try {
            $item = Get-Item -LiteralPath $current -Force -ErrorAction Stop
        } catch {
            return $false
        }
        if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            return $false
        }
    }
    return $true
}

function Invoke-PowerShellFlasherServer {
    param(
        [string]$RepoRoot,
        [int]$PortNumber
    )

    $docsDir = [System.IO.Path]::GetFullPath((Join-Path $RepoRoot 'docs'))
    $comparison = [System.StringComparison]::Ordinal
    if ($env:OS -eq 'Windows_NT') {
        $comparison = [System.StringComparison]::OrdinalIgnoreCase
    }

    $listener = $null
    try {
        $listener = New-Object System.Net.Sockets.TcpListener -ArgumentList ([System.Net.IPAddress]::Loopback), $PortNumber
        $listener.Start()
    } catch {
        throw "Could not listen on port $PortNumber. Stop the other program or use another -Port. $($_.Exception.Message)"
    }

    Write-Host "Using the built-in PowerShell server (Node.js was not used)."
    Write-Host ""
    Write-Host "Muse Thing web flasher is running:" -ForegroundColor Cyan
    Write-Host "  http://localhost:$PortNumber/flasher/"
    Write-Host "Serving $docsDir on 127.0.0.1 only. Press Ctrl+C to stop."
    Open-FlasherBrowser -Url "http://localhost:$PortNumber/flasher/"

    try {
        while ($true) {
            $client = $listener.AcceptTcpClient()
            try {
                $client.ReceiveTimeout = 5000
                $client.SendTimeout = 5000
                $stream = $client.GetStream()
                $stream.ReadTimeout = 5000
                $stream.WriteTimeout = 5000

                $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::ASCII, $false, 4096, $true)
                $requestLine = $reader.ReadLine()
                if ([string]::IsNullOrWhiteSpace($requestLine)) {
                    continue
                }
                while ($true) {
                    $headerLine = $reader.ReadLine()
                    if ($null -eq $headerLine -or $headerLine -eq '') {
                        break
                    }
                }

                $parts = $requestLine.Split(' ')
                if ($parts.Length -lt 2) {
                    Send-FlasherText -Stream $stream -StatusCode 400 -Reason 'Bad Request' -Message 'Bad request.'
                    continue
                }
                $method = $parts[0].ToUpperInvariant()
                $target = $parts[1]
                $headOnly = ($method -eq 'HEAD')

                if ($method -ne 'GET' -and $method -ne 'HEAD') {
                    Send-FlasherText -Stream $stream -StatusCode 405 -Reason 'Method Not Allowed' -Message 'Method not allowed.' -ExtraHeaders @{ Allow = 'GET, HEAD' } -HeadOnly $headOnly
                    continue
                }
                if (-not $target.StartsWith('/')) {
                    Send-FlasherText -Stream $stream -StatusCode 400 -Reason 'Bad Request' -Message 'Bad request.' -HeadOnly $headOnly
                    continue
                }

                $rawPath = $target
                $queryIndex = $rawPath.IndexOf('?')
                if ($queryIndex -ge 0) {
                    $rawPath = $rawPath.Substring(0, $queryIndex)
                }
                $decodedPath = ''
                try {
                    $decodedPath = [System.Uri]::UnescapeDataString($rawPath)
                } catch {
                    Send-FlasherText -Stream $stream -StatusCode 400 -Reason 'Bad Request' -Message 'Bad request.' -HeadOnly $headOnly
                    continue
                }
                if ($decodedPath.IndexOf([char]0) -ge 0) {
                    Send-FlasherText -Stream $stream -StatusCode 400 -Reason 'Bad Request' -Message 'Bad request.' -HeadOnly $headOnly
                    continue
                }
                $decodedPath = $decodedPath.Replace('\', '/')
                $segments = @($decodedPath.Split('/') | Where-Object { $_ -ne '' })
                $badSegment = $false
                foreach ($segment in $segments) {
                    if ($segment -eq '..' -or $segment -eq '.') {
                        $badSegment = $true
                        break
                    }
                }
                if ($badSegment) {
                    Send-FlasherText -Stream $stream -StatusCode 400 -Reason 'Bad Request' -Message 'Bad request.' -HeadOnly $headOnly
                    continue
                }

                if ($decodedPath -eq '/') {
                    Send-FlasherResponse -Stream $stream -StatusCode 302 -Reason 'Found' -ContentType 'text/plain; charset=utf-8' -Body ([byte[]]@()) -ExtraHeaders @{ Location = '/flasher/' } -HeadOnly $headOnly
                    continue
                }
                if ($segments.Count -eq 1 -and $segments[0] -eq 'flasher' -and -not $decodedPath.EndsWith('/')) {
                    Send-FlasherResponse -Stream $stream -StatusCode 302 -Reason 'Found' -ContentType 'text/plain; charset=utf-8' -Body ([byte[]]@()) -ExtraHeaders @{ Location = '/flasher/' } -HeadOnly $headOnly
                    continue
                }

                $relative = ($segments -join [System.IO.Path]::DirectorySeparatorChar)
                $candidate = [System.IO.Path]::GetFullPath((Join-Path $docsDir $relative))
                if (-not (Test-PathInsideRoot -RootFull $docsDir -CandidateFull $candidate -Comparison $comparison)) {
                    Send-FlasherText -Stream $stream -StatusCode 404 -Reason 'Not Found' -Message 'Not found.' -HeadOnly $headOnly
                    continue
                }

                if (Test-Path -LiteralPath $candidate -PathType Container) {
                    if (-not $rawPath.EndsWith('/')) {
                        $location = $rawPath + '/'
                        Send-FlasherResponse -Stream $stream -StatusCode 302 -Reason 'Found' -ContentType 'text/plain; charset=utf-8' -Body ([byte[]]@()) -ExtraHeaders @{ Location = $location } -HeadOnly $headOnly
                        continue
                    }
                    $candidate = Join-Path $candidate 'index.html'
                    if (-not (Test-PathInsideRoot -RootFull $docsDir -CandidateFull $candidate -Comparison $comparison)) {
                        Send-FlasherText -Stream $stream -StatusCode 404 -Reason 'Not Found' -Message 'Not found.' -HeadOnly $headOnly
                        continue
                    }
                }

                if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) {
                    Send-FlasherText -Stream $stream -StatusCode 404 -Reason 'Not Found' -Message 'Not found.' -HeadOnly $headOnly
                    continue
                }

                $body = $null
                try {
                    $body = [System.IO.File]::ReadAllBytes($candidate)
                } catch {
                    Send-FlasherText -Stream $stream -StatusCode 500 -Reason 'Internal Server Error' -Message 'Could not read the requested file.' -HeadOnly $headOnly
                    continue
                }
                $contentType = Get-FlasherContentType -FilePath $candidate
                Send-FlasherResponse -Stream $stream -StatusCode 200 -Reason 'OK' -ContentType $contentType -Body $body -HeadOnly $headOnly
            } catch {
                try {
                    $stream = $client.GetStream()
                    Send-FlasherText -Stream $stream -StatusCode 500 -Reason 'Internal Server Error' -Message 'Internal server error.'
                } catch {
                    # The client disconnected before a response could be sent.
                }
            } finally {
                $client.Close()
            }
        }
    } finally {
        $listener.Stop()
    }
}

$repoRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$flasherIndex = Join-Parts $repoRoot @('docs', 'flasher', 'index.html')
if (-not (Test-Path -LiteralPath $flasherIndex -PathType Leaf)) {
    throw "The flasher page was not found at $flasherIndex. Run this script from the repository scripts folder."
}
$serverScript = Join-Parts $repoRoot @('scripts', 'serve-flasher.mjs')
if (-not (Test-Path -LiteralPath $serverScript -PathType Leaf)) {
    throw "The local server script was not found at $serverScript."
}

Write-Host "Muse Thing web flasher setup"
Write-Host ""
Show-DeviceStatus
Show-ImageHint -RepoRoot $repoRoot

if (-not (Test-PortAvailable -PortNumber $Port)) {
    throw "Port $Port is already in use. Stop the other server or use another -Port, for example -Port 8010."
}

$nodePath = Find-Node
$useNode = $false
if ($Server -eq 'node') {
    if (-not $nodePath) {
        throw "Node.js was not found. Install Node.js or use -Server powershell."
    }
    $useNode = $true
} elseif ($Server -eq 'auto' -and $nodePath) {
    $useNode = $true
}

$url = "http://localhost:$Port/flasher/"

if ($useNode) {
    Write-Host ""
    Write-Host "Using Node.js server: $nodePath"
    $process = Start-NodeFlasherServer -NodePath $nodePath -RepoRoot $repoRoot -PortNumber $Port
    try {
        Write-Host ""
        Write-Host "Muse Thing web flasher is running:" -ForegroundColor Cyan
        Write-Host "  $url"
        Write-Host "Serving $repoRoot\docs on 127.0.0.1 only. Press Ctrl+C to stop."
        Open-FlasherBrowser -Url $url
        while (-not $process.HasExited) {
            Start-Sleep -Milliseconds 500
        }
        $exitCode = $process.ExitCode
        if ($exitCode -ne 0) {
            throw "The flasher server stopped with exit code $exitCode."
        }
    } finally {
        if (-not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
} else {
    Invoke-PowerShellFlasherServer -RepoRoot $repoRoot -PortNumber $Port
}
