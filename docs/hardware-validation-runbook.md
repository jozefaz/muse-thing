# Muse Thing hardware validation runbook

Use this on a real Car Thing with a build host. Run steps in order and record
each result in the evidence table. Keep serial/UART access ready before you
flash anything. Commands run in the repo root unless noted.

Known unknowns on first hardware run: Yocto recipe resolution and rootfs
headroom, panel/touch/evdev behavior, PDM mic capture, real BlueZ D-Bus backend,
BlueALSA A2DP playback, BLE Muse pairing sharing the radio with A2DP, USB role
switch, browser WebUSB flashing on Windows, USB DAC audio, `aplay` chime tail,
Muse cloud calls, and OTA.

## 1. Build host prep

Prerequisites: a Linux host (or WSL2 Ubuntu on Windows, see 1.1) with Docker
or Podman, `kas-container`, `git`, `python3`, and `flashthing-cli` for native
flashing. `node` is optional for the JS syntax check and flasher ZIP tests.
Flashing can also run natively or in a browser on Windows (see Sections 2.3,
2.4, and 2.6). If a dev image ZIP is already on the Releases page (Section
1.2), skip the local build and go to Section 2.

```sh
cd <repo>
scripts/build-preflight.sh --checks
# or: just check && just test
```

If preflight passes, build. `python3-cryptography` is the heaviest new native
package; build it first if the full image fails early:

```sh
just build
# equivalent: kas-container build kas/musething.yml
```

Heavy dependency first (optional):

```sh
kas-container shell kas/musething.yml
# inside the shell:
bitbake python3-cryptography
exit
just build
```

Check build output:

```sh
# Rootfs headroom: watch superbird-headroom-check and the size report from
# the image build. Prod rootfs slot is 516 MiB.
ls -lh build/tmp/deploy/images/superbird/
# Kernel options actually built (expect =y for both lines):
find build/tmp/work -path '*linux-superbird*/build/.config' \
  -exec grep -E '^CONFIG_(SND_USB_AUDIO|USB_DWC2_DUAL_ROLE)=y$' {} +
# Recipe/package sanity:
kas-container shell kas/musething.yml
# inside the shell:
bitbake -e musething-prod-image | grep -E '^IMAGE_INSTALL='
exit
```

Expected artifacts:

- `musething-dev-image-superbird-flashthing.zip`
- `musething-prod-image-superbird-flashthing.zip`
- `musething-update-{dev,prod}[-delta]-superbird.swu`

### 1.1 Build on Windows with WSL2

Use WSL2 Ubuntu for the `just`/`kas-container` workflow. `kas-container`
expects a Linux shell, bind mounts, and a Linux container engine, so it does
not run natively on Windows. On Windows 11 you can instead use
`.\scripts\build-windows.ps1` with Windows Podman (it runs the kas container
directly, with no nested containers) or GitHub Actions (Section 1.3). Native
Windows is also fine for flashing (Sections 2.3 and 2.6). These Windows scripts
are new and have not been run on a real Windows laptop in this workspace.

1. Install WSL2 and Ubuntu from an Administrator PowerShell, then reboot and
   open Ubuntu to create your Linux user:

   ```powershell
   wsl --install -d Ubuntu
   ```

2. Install Docker Desktop for Windows with the WSL2 backend. In Docker Desktop,
   open **Settings → Resources → WSL integration**, enable your Ubuntu distro,
   and apply. In Ubuntu, check that `docker version` works without `sudo`.
   (Installing Docker Engine inside Ubuntu also works if you prefer.)

3. In Ubuntu, install the build tools and `kas-container`:

   ```sh
   sudo apt update
   sudo apt install -y git python3 python3-venv curl ca-certificates
   curl -fsSL https://raw.githubusercontent.com/siemens/kas/master/kas-container -o /tmp/kas-container
   sudo install -m 0755 /tmp/kas-container /usr/local/bin/kas-container
   ```

   Optionally install `just` from https://github.com/casey/just or your distro
   package. `kas-container build kas/musething.yml` works without it.

4. Clone the repository inside the WSL Linux filesystem, not under `/mnt/c`.
   Builds are much faster and file permissions are correct there:

   ```sh
   cd ~
   git clone <repo-url> muse-thing
   cd muse-thing
   git checkout <branch-to-test>
   ```

   Give WSL enough free disk and memory for Yocto plus Chromium. At least
   50 GiB free disk and 16 GiB RAM are recommended. If needed, set memory and
   disk limits in `%USERPROFILE%\.wslconfig` and run `wsl --shutdown`, then
   reopen Ubuntu.

5. Run preflight and build the dev image:

   ```sh
   scripts/build-preflight.sh --checks
   kas-container build kas/musething.yml
   ```

6. The flash zip is inside WSL at:
   `build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip`.
   Copy it to Windows for native or browser flashing (Sections 2.3 and 2.6), or
   flash from WSL with Section 2.4.

### 1.2 Build and publish the dev image with GitHub Actions

To get flashable images without a local build, use the workflow
`.github/workflows/dev-image-release.yml` (display name **Build images and
publish release**). The default build runs
`kas-container build --target musething-dev-image kas/musething.yml`. A manual
run can also choose:

- **Release set:** `dev` (default), `prod` (`--target musething-prod-image`),
  or `all` (plain `kas-container build kas/musething.yml`, which builds both
  first-flash ZIPs and all six targets, including the OTA payloads).
- **Mark the release as a prerelease:** on by default.
- **Dry run:** run the build and validation, skip the publish job.
- **Clean build:** delete `build/` before building.
- **Hardware verified** and **hardware evidence URL:** leave hardware verified
  off unless an HTTPS link records real Car Thing validation. The marker is
  written into the manifest and release notes.

1. Open **Actions → Build images and publish release → Run workflow**.
2. Select the branch to build and enter a release tag, for example
   `dev-image-2027-01-15`. Choose the release set and options above.
3. Wait for the **build** job. It checks each selected first-flash ZIP with
   `unzip -t` and `scripts/check-flashable-zip.mjs` (flash metadata plus a
token-block staging test with a dummy token), rejects missing OTA files, and
   uploads the    release files as an artifact after clearing old `release/` and
   `release-meta/` folders. For `all`, expected OTA files are the dev and prod
   full `.swu` files and both `.delta.swu` files.
4. The **publish** job runs only when `dry_run` is false. It downloads the
   release files, rechecks every `.sha256`, rejects a tag that points to
   another commit, writes `musething-{dev,prod}-image-manifest.json`, builds
   release notes with changes since the previous release, attests
   `release/*` with GitHub artifact attestations, and creates or updates the
   GitHub Release. Re-run failed jobs can repeat only this short job.
5. Download the ZIP or OTA files from
   [Releases](https://github.com/jozefaz/muse-thing/releases), check the
   files, and use the ZIP in Section 2.6.

Release assets include the first-flash ZIPs, OTA `.swu` files, `.sha256`
files, and one manifest per image. Each manifest records the tag, commit,
asset name and URL, size, SHA-256, hardware verification status, and
provenance. The build job also writes `/etc/musething-build.json` into the
image, so Settings and Diagnostics show the build tag, commit, and run link.
The Pages workflow copies the newest non-draft dev manifest from Releases to
`docs/flasher/latest-dev.json` after a release or branch push. The flasher
shows that release card and blocks a flash when the selected ZIP does not
match the expected checksum. Verify a downloaded file with:

```sh
gh attestation verify musething-dev-image-superbird-flashthing.zip --repo jozefaz/muse-thing
```

You can also push a tag that starts with `dev-image-`. The workflow builds the
dev image for that commit and marks the release as a prerelease. A re-run with
the same tag on the same commit replaces the release files. If the tag already
points to a different commit, the publish step fails; use a new tag.

Runner disk and time limits:

| Runner | CPU, RAM, disk | Job time limit | Fit for this build |
| --- | --- | --- | --- |
| `ubuntu-latest` (default) | 4 vCPU, 16 GB RAM, 14 GB SSD | 6 hours | Not enough disk for a clean build; can also hit the time limit |
| Larger Linux hosted runner (GitHub Team or Enterprise Cloud) | 4 vCPU, 16 GB RAM, 150 GB SSD or more | 6 hours | Enough disk; the 4 vCPU size can still hit the time limit |
| Self-hosted Linux runner | Host hardware; use at least 50 GiB free disk and 16 GB RAM | 12 hours in this workflow (GitHub allows up to 5 days) | Best fit for clean builds and repeated runs |

The workflow stops early if free disk is below 50 GiB, deletes unused
preinstalled tools on GitHub-hosted runners before the build, and uses a
12-hour build timeout. A clean Yocto build still needs about 50 GiB of free
disk.
Set the repository variable `MUSETHING_BUILD_RUNNER`
(Settings → Secrets and variables → Actions → Variables) to a larger Linux
runner label or a self-hosted runner label to use either option. Optional
repository variables `MUSETHING_SSTATE_DIR` and `MUSETHING_DL_DIR` point
BitBake at shared cache directories on self-hosted runners. On self-hosted
runners, checkout keeps the `build/` directory, so later runs reuse kas
downloads and build output unless **clean build** is on. A self-hosted runner
needs Docker or Podman, `curl`, `gh`, Node.js 20 or newer, `unzip`, `git`,
`python3`, and at least 50 GiB of free disk. Run `scripts/setup-ci-runner.sh` to
check the host, or `sudo scripts/setup-ci-runner.sh --install` to install
missing apt packages and Node.js 22 when needed. The workflow also checks
Node.js and the container engine before the build starts.

On a Windows 11 laptop with WSL 2, use
`powershell -ExecutionPolicy Bypass -File .\scripts\setup-podman-runner.ps1`.
It checks for Podman and starts installation with `winget` or the official
installer when Podman is missing. Then it creates or starts a Podman machine
and runs a persistent GitHub Actions runner container
(`musething-github-runner`) with the label `musething-yocto`. Get a runner
registration token from **Settings → Actions → Runners → New self-hosted
runner** and paste it at the secure prompt. Add `-Recreate` to replace the
container, `-MemoryMb 16384` for a 16 GB machine, or `-Pat`/`GITHUB_PAT` to
create a short-lived registration token from a personal access token. This is the community `myoung34/github-runner` image. The container does not
mount the host Podman socket, so the kas image build still needs another
runner setup or extra container-engine access.

First-run checklist (not yet done in this workspace):

- Record the run URL, runner label, peak disk use, duration, and result in the
  evidence table.
- Check that build identity appears in Settings and Diagnostics on the image.
- Verify the release manifest, attestation, release notes, and the latest dev
  card on the Pages flasher.
- Treat the release as unverified on hardware until the Section 2.6 checks
  pass and a maintainer reruns with **hardware verified** and an evidence URL.

This workflow has not run in this workspace.

### 1.3 Build or download an image from Windows

Use `scripts\build-windows.ps1` in Windows PowerShell 5.1 or newer. It has two
methods:

- `podman` (auto default when Podman is installed): pulls
  `ghcr.io/siemens/kas/kas:5.5` and runs
  `podman run ... kas build --target musething-dev-image kas/musething.yml`
  with the repository mounted at `/repo` and `/work`. It does not use
  `kas-container` or nested containers. Needs about 50 GiB free disk and
  16 GiB RAM; `-SkipDiskCheck` overrides the disk check.
- `github`: dispatches `.github/workflows/dev-image-release.yml` with `gh`,
  watches the run, and downloads the flashable ZIP and `.sha256` into
  `%USERPROFILE%\Downloads\musething`. If `gh` is missing or not logged in,
  the script downloads the latest dev image ZIP and `.sha256` from GitHub
  Releases, verifies the ZIP SHA-256, and saves both files in the download
  folder. If that download fails or its checksum does not match, it opens the
  workflow page and prints the inputs instead.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Method github -Tag dev-image-2027-01-15 -ReleaseSet dev
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Method podman -ReleaseSet dev
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Method podman -DryRun
```

Options: `-ReleaseSet dev|prod|all` (default `dev`), `-Tag` (GitHub Actions),
`-Prerelease $false`, `-CleanBuild`, `-DryRun` (GitHub Actions: build and
validate but skip publish; Podman: print the command only), `-Ref`,
`-Repo owner/name`, `-DownloadDir`, `-NoWait`, and `-NoOpen`. A local build
writes `build\tmp\deploy\images\superbird\musething-dev-image-superbird-flashthing.zip`
and a matching `.sha256` beside it, then prints the flasher commands. The
first local build downloads the kas image, layers, and sources and can take
hours. On GitHub, the default `ubuntu-latest` runner has too little disk for a
clean build; set `MUSETHING_BUILD_RUNNER` as in Section 1.2.

**Check the GitHub Releases fallback in Windows PowerShell 5.1.** Use a public
repository with a published dev release. Open Windows PowerShell 5.1
(`powershell.exe`, not `pwsh`) from the repository root, confirm
`$PSVersionTable.PSVersion` shows 5.1, then run:

```powershell
$env:Path = (($env:Path -split ';') | Where-Object { $_ -and -not (Test-Path (Join-Path $_ 'gh.exe')) }) -join ';'
Remove-Item Env:GITHUB_TOKEN, Env:GH_TOKEN -ErrorAction SilentlyContinue
$testDir = Join-Path $env:TEMP 'musething-fallback-test'
Remove-Item $testDir -Recurse -Force -ErrorAction SilentlyContinue
powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1 -Method github -DownloadDir $testDir -NoOpen
```

The first line removes `gh.exe` from `PATH` for this window only. The next
line removes optional GitHub tokens so the public lookup runs without login.
A successful run prints:

- `GitHub CLI (gh) was not found. Trying GitHub Releases directly instead.`
  (or `GitHub CLI is not logged in. Trying GitHub Releases directly instead.`)
- `Latest dev release: <tag>`
- `Downloaded the latest dev image from GitHub Releases:`
- the ZIP and `.sha256` paths under `$testDir`, the SHA-256, and
  `The ZIP SHA-256 matches the downloaded .sha256 file.`

Run `Get-ChildItem $testDir` to see both files. A `404` warning means the
repository or its dev release is not public. Remove `$testDir` when done.

This script was checked with PowerShell 7 parsing and mocked `podman`/`gh`
flows only. It has not run a real Yocto build or GitHub dispatch.

## 2. Flash the dev image and get access

Flash the **dev image first** (Weston desktop, VNC, `evtest`, `amixer`, extra
shell tools). Use prod only after dev checks pass.

### 2.1 Enter maskrom mode

1. Unplug the Car Thing from USB.
2. Hold presets **1** and **4** together.
3. While holding them, plug a USB-C **data** cable from the Car Thing into the
   laptop. Use a direct port or a known-good data hub, not a charge-only cable.
4. Keep holding until Windows or Linux lists the USB device `1b8e:c003`
   (Amlogic maskrom). Then release both buttons.
5. If the device is not detected, unplug it and repeat with another cable or
   port. Do not unplug or move the device while flashing.

On Windows, after installing the tools in Section 2.3, 2.4, or 2.6, check for
the maskrom device with:

```powershell
Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like '*VID_1B8E&PID_C003*' }
```

On Linux or WSL, use `lsusb | grep -i 1b8e:c003`.

### 2.2 Flash from Linux

```sh
sudo flashthing-cli --setup   # one-time udev rule for USB access
superbird-reboot-to-maskrom   # only from a booted device shell
# or hold presets 1+4 while plugging USB
flashthing-cli build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip
```

If the device is not found or permission is denied after flashing in a fresh
session, run the flash command with `sudo`. Let the tool finish; the device
reboots into device mode.

### 2.3 Flash from Windows (native PowerShell)

Use this path when you want to flash directly from Windows with
`flashthing-cli`. The automation script runs the same steps:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1
# or with an explicit ZIP:
powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1 -ZipPath .\build\tmp\deploy\images\superbird\musething-dev-image-superbird-flashthing.zip
```

It finds the newest image ZIP when `-ZipPath` is omitted, prints the SHA-256,
checks an adjacent `.sha256`, waits up to 60 seconds (`-WaitSeconds`) for the
maskrom device, and runs `flashthing-cli`. Use `-InstallCli` to run
`cargo install flashthing-cli`, `-DryRun` to print the command without
flashing, or `-SkipZipCheck` to skip the optional Node.js ZIP check. The
manual steps below show what it runs and how to install the USB driver.

1. Copy the dev zip from WSL to Windows. In Ubuntu:

   ```sh
   cp build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip \
      /mnt/c/Users/<your-windows-user>/Downloads/
   ```

2. Install Rust from https://rustup.rs, open a **new** PowerShell, and install
   the flasher:

   ```powershell
   cargo install flashthing-cli
   flashthing-cli --help
   ```

3. Put the Car Thing in maskrom mode (Section 2.1). If Windows does not detect
   it, install the USB driver. FlashThing notes that its Windows driver support
   is untested; the official suggestion is the Terbium driver script from an
   Administrator PowerShell:

   ```powershell
   irm https://driver.terbium.app/get | iex
   ```

   Replug the Car Thing in maskrom mode after installing the driver.

4. Flash the dev image:

   ```powershell
   flashthing-cli $env:USERPROFILE\Downloads\musething-dev-image-superbird-flashthing.zip
   ```

   If it reports `could not find device`, check the maskrom entry, try a direct
   USB port, confirm the device appears with the PowerShell check in Section
   2.1, and make sure no other program is using the device.

5. Wait until `done!` appears. The device reboots into device mode. Unplug and
   replug USB if it does not restart by itself. Do not unplug during the write.

### 2.4 Flash from WSL2 with usbipd-win

WSL2 cannot see USB devices by default. Forward the Car Thing from Windows to
WSL with `usbipd-win` (Windows 11 and current Windows 10).

1. In an Administrator PowerShell, install `usbipd-win`, then close and reopen
   the terminal:

   ```powershell
   winget install --exact --interactive dorssel.usbipd-win
   ```

2. Put the Car Thing in maskrom mode (Section 2.1).
3. In an Administrator PowerShell, list USB devices and find the BusID for the
   Amlogic device or `1b8e:c003`:

   ```powershell
   usbipd list
   ```

4. Share the device once, then attach it to WSL:

   ```powershell
   usbipd bind --busid <BUSID>
   usbipd attach --wsl --busid <BUSID> --auto-attach
   ```

   `bind` is a one-time step for that port/device. `--auto-attach` reconnects
   the device if it resets or re-enumerates during flashing. On older
   `usbipd-win` versions without that flag, omit it and run `usbipd attach`
   again if the device disappears.

5. In Ubuntu, install USB tools and libusb, confirm the device is visible, then
   install the flasher:

   ```sh
   sudo apt install -y usbutils libusb-1.0-0 libusb-1.0-0-dev pkg-config build-essential
   lsusb | grep -i 1b8e:c003
   ```

   Install Rust if `cargo` is missing (`curl https://sh.rustup.rs -sSf | sh`,
   then source `$HOME/.cargo/env`), then:

   ```sh
   cargo install flashthing-cli
   sudo flashthing-cli --setup
   ```

6. Flash from the repo root in Ubuntu:

   ```sh
   flashthing-cli build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip
   ```

   If permission is denied, use `sudo flashthing-cli` with the same path. If
   the device drops out during the write, run `usbipd list` in PowerShell and
   attach it again.

7. After `done!`, release the device from WSL so Windows can use the USB
   network gadget:

   ```powershell
   usbipd detach --busid <BUSID>
   ```

   The device may reset and detach by itself. Detach if it is still attached.

### 2.5 USB network and SSH on Windows after first boot

After the dev image boots in device mode, the Car Thing exposes its USB-C
gadget network. Windows normally creates a new USB Ethernet/RNDIS adapter.

```powershell
Get-NetAdapter
ipconfig
ssh root@musething.local
```

- Wait for Windows to finish driver setup and DHCP on the new adapter. If the
  `.local` name does not resolve, run `ipconfig` and look for the USB adapter's
  IPv4 address and gateway; try the device address (`ssh root@<ip>`) from that
  subnet.
- Windows' built-in OpenSSH client works in PowerShell. The image sets an empty
  root password; set one with `passwd` if the device is reachable by others.
- If the device is still attached through `usbipd`, Windows cannot see the
  network adapter. Run `usbipd detach --busid <BUSID>` first.
- If Windows does not bind the CDC-NCM gadget, connect a UART adapter and use a
  serial terminal, or test from a Linux host. Record this in the evidence table.

On Linux or WSL2 with a directly visible USB network interface, use:

```sh
ssh root@musething.local
# The image sets an empty root password; set one if the device is reachable
# by others: passwd
```

Host mode removes USB gadget SSH. Keep a UART adapter connected or a USB
Ethernet adapter on a powered hub ready before switching roles. If the network
name does not resolve, find the address on the host USB interface or use UART.

### 2.6 Flash from a browser (WebUSB)

The static page in `docs/flasher/` uses FlashThing WebUSB. It reads a locally
selected dev image zip in the browser, validates `meta.json`, checks that its
payload files are present, and flashes the Car Thing in maskrom mode. It also
has an optional Muse SDK token field that stages the token in the image for
first-boot import. It needs no back-end server. Open it on GitHub Pages (the workflow
`.github/workflows/pages.yml` publishes `docs/`; set the Pages source to
**GitHub Actions**) or serve `docs/` locally:

```sh
node scripts/serve-flasher.mjs
# or: just flasher-serve
# or on Linux with Python: python3 -m http.server 8000 --directory docs
# open http://localhost:8000/flasher/ in desktop Chrome or Edge
```

On Windows, `powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1`
starts the local server (Node.js or a built-in PowerShell server), checks for
the maskrom device, and opens Chrome or Edge. Use an HTTPS URL or localhost.
On Linux, add a udev rule for browser USB access. For the Windows test with a
real Car Thing, follow Section 2.6.1.

#### 2.6.1 Test the browser flasher on Windows

Use a Windows laptop with desktop Chrome or Edge and a real Car Thing. Record
the outcome in Section 2.6.2.

For a scripted run from the repository root, use:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\test-browser-flasher.ps1
```

The script finds or downloads the latest dev ZIP and release manifest, starts
the local flasher server, opens Chrome or Edge, and checks the latest-release
card, checksum blocking, and token field on the page. It selects the ZIP,
clicks **Flash Car Thing**, and opens the USB prompts for you. You still paste
the token, put the Car Thing in maskrom mode, and choose the device in each
browser USB dialog. After the first boot, the script runs the SSH checks and
confirms `SDK token: present`, `musething-import-token.service` success, and a
zeroed staging block. Press Enter if SSH asks for the empty root password.
Options: `-ZipPath <zip>`, `-LatestManifest <path>`, `-TokenFile <path>`,
`-DeviceHost <host>`, and `-ChecksOnly` to stop after the browser checks.

1. **Prepare the dev image zip.** Download
   `musething-dev-image-superbird-flashthing.zip` from the Releases page (built
   by the workflow in Section 1.2), build it on Windows with
   `.\scripts\build-windows.ps1` (Section 1.3), or build it on WSL2
   (Section 1.1) and copy it to Windows. To copy a WSL2 build, in Ubuntu:

   ```sh
   cp build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip \
      /mnt/c/Users/<your-windows-user>/Downloads/
   ```

   In PowerShell, record the file hash:

   ```powershell
   Get-FileHash "$env:USERPROFILE\Downloads\musething-dev-image-superbird-flashthing.zip" -Algorithm SHA256
   ```

2. **Open the flasher page.** In Chrome or Edge, open the GitHub Pages site
   from the workflow, or start the local flasher on Windows from the
   repository root:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1
   # optional: add -ZipPath <path> to print that ZIP's SHA-256
   ```

   The script prints whether the Car Thing is in maskrom mode, serves `docs/`
   at `http://localhost:8000/flasher/` using Node.js or a built-in PowerShell
   server, and opens Chrome or Edge. It keeps serving until you press Ctrl+C.
   You can also run `py -m http.server 8000 --directory docs` manually, but
   the launcher guarantees the `application/wasm` MIME type for the FlashThing
   module. Check that the status chip says **WebUSB ready**. If it says **WebUSB
   unavailable**, use Chrome or Edge over HTTPS or localhost. With a published
   dev release, the **Latest published dev image** card shows the tag, version,
   commit, size, hardware status, and SHA-256.

3. **Select the dev zip and check its checksum.** Click **Select image ZIP**
   (or drop the zip on the box) and choose
   `musething-dev-image-superbird-flashthing.zip`. Wait for the **Image
   checked** message. Paste the `.sha256` line into **Verify the release
   checksum**, or
   click **Use this checksum** on the latest release card before selecting the
   file. Confirm the Checksum row says **Matches expected checksum** and the
   note says **Checksum matches**. A mismatch or invalid checksum disables
   **Flash Car Thing**; download the file again and recheck. Check the Image,
   Version, Description, Steps, and Payload rows. **Flash Car Thing** is now
   enabled.

   Optional token test (mainline `metadataVersion: 2` images only): paste the
   Muse SDK token into **Muse SDK token (API key)**. Confirm the field masks
   the value, **Show** reveals it, and a valid token shows **Token looks
   valid. It will be added on first boot.** Clear the field to test a flash
   without a token. With a token, the step count increases by one after the
   flash starts, and the field clears after **Flash complete.**

4. **Enter maskrom mode.** Follow Section 2.1: unplug USB, hold presets **1**
   and **4**, plug the USB-C data cable into the laptop, keep holding until
   Windows lists `1b8e:c003`, then release both buttons. Check in PowerShell:

   ```powershell
   Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like '*VID_1B8E&PID_C003*' }
   ```

   Expected: one present device. If the list is empty, try another USB-C data
   cable or port and repeat this step.

5. **Install the Windows USB driver once.** With the Car Thing connected in
   maskrom mode, open an Administrator PowerShell and run the Terbium driver
   script (same as Section 2.3):

   ```powershell
   irm https://driver.terbium.app/get | iex
   ```

   Follow the script prompts and click **Done** if it shows that button. Replug
   the Car Thing in maskrom mode after the driver installs, then repeat the
   `Get-PnpDevice` check from step 4. Skip this step if you already installed
   the Terbium driver; if the browser cannot see the device in step 6, return
   here.

   FlashThing notes that Windows driver support is untested. If the browser
   still cannot see the device, check Device Manager for a driver error and
   repeat this step. Close `flashthing-cli`, other flasher tabs, and any other
   program that can claim the Car Thing.

6. **Start the flash and allow USB access.** Click **Flash Car Thing**. When
   **Allow USB access** appears, click **Choose Car Thing**. In the browser
   dialog, choose **GX-CHIP** (the maskrom device with USB ID `1b8e:c003`; the
   label can differ) and click **Connect**.

   The device then resets into burn mode. If the page shows **Reconnect the
   Car Thing**, click **Reconnect Car Thing**. In the browser dialog choose
   **unknown device from Amlogic, Inc** (or the entry with USB ID
   `1b8e:c003`) and click **Connect**. If the page reconnects by itself,
   continue. Keep the Car Thing connected and this tab open.

   If the browser dialog closes without a choice, click **Choose Car Thing**
   again.

7. **Watch the progress.** The page shows the step, percent, rate, and activity
   log. Do not unplug the Car Thing, close the tab, or start another flasher
   while the bar moves. Wait for **Flash complete.** and 100%.

8. **Confirm the first boot.** The Car Thing restarts in device mode. If it
   does not reconnect by itself, unplug and replug USB. Wait for the Windows
   USB network adapter (Section 2.5), then connect:

   ```powershell
   ssh root@musething.local
   ```

   If `.local` does not resolve, use the USB adapter's IPv4 address from
   `ipconfig` as described in Section 2.5. On the device, run:

   ```sh
   musething-doctor
   ```

   Expected: SSH works and the doctor has no FAIL lines. If you pasted a token,
   run `musething-setup --show`; it must show `SDK token: present` and must not
   print the token. Run `systemctl status musething-import-token` and confirm
   the raw `env` partition tail at offset `size - 4096` is zero after import.

9. **If the flash stops.** Capture the red message under **Flash stopped.** and
   the activity log. Then click **Try again**, **Flash Car Thing**, and
   **Choose Car Thing** for the retry:
   - **Cancelled**: put the Car Thing in maskrom mode, then retry.
   - **Car Thing not found** or **not in maskrom mode**: unplug, hold presets
     1+4, and plug USB again before the retry. Handle the **Reconnect the Car
     Thing** prompt if it appears.
   - **WebUSB unavailable**: use desktop Chrome or Edge over HTTPS or localhost.
   - **USB access or claim error**: close other flasher tabs and tools, check
     the Terbium driver, and replug in maskrom mode. If you used older flashing
     tools before, uninstall any old **GX-CHIP** or **WorldCup** driver in
     Device Manager and run the driver script again.
   - **Lost connection**: keep the device connected if possible and re-enter
     maskrom mode before the retry. If it still fails, reflash the last good
     zip with Section 2.3, 2.4, or 2.6.

#### 2.6.2 Record the Windows browser flasher result

Fill this table after the run. Save screenshots and a copy of the activity log
outside `docs/` (for example in `.run/evidence/<date>/`), or attach them to the
PR/notes. Files under `docs/` are published to GitHub Pages.

| Field | Result |
| --- | --- |
| Date and tester | |
| Windows version and laptop | |
| Browser and version | |
| Page URL | |
| Dev zip path and SHA-256 | |
| Dev zip passed the page check (image details shown) | |
| Terbium driver script run (yes/no) | |
| `Get-PnpDevice` found `1b8e:c003` | |
| Browser chooser showed `GX-CHIP` / the Amlogic device | |
| Page reached **Flash complete.** at 100% | |
| Reconnect prompt handled (yes/no/not shown) | |
| Device rebooted and SSH worked | |
| `musething-doctor` result | |
| Optional token field imported the SDK token on first boot (yes/no/not tested) | |
| Overall result (Pass/Fail) | Pending (run Section 2.6.1) |
| Notes, error text, log/screenshot path | |

## 3. First boot and service checks

On the device:

```sh
systemctl --no-pager --full status musethingd bluealsa bluetooth
journalctl -u musethingd -b --no-pager | tail -80
curl -s http://127.0.0.1:8787/api/health
curl -s http://127.0.0.1:8787/api/state | python3 -m json.tool | head -80
ls -la /var/lib/musething /var/lib/musegadget
stat -c '%a %n' /var/lib/musething/settings.json
python3 -c 'import musegadget, cryptography, websockets, dbus, gi; print("imports ok")'
bluetoothctl show
aplay -L | grep bluealsa
aplay -l
arecord -l
cat /proc/bus/input/devices
```

Run the doctor (installed by the image) and save its output:

```sh
musething-doctor 2>&1 | tee /tmp/musething-doctor.log
```

Expected: `musethingd`, `bluealsa`, and `bluetooth` are active; health returns
`ok: true`; settings file is mode `600`; imports succeed; `aplay -L` lists a
BlueALSA PCM; `aplay -l` lists cards; input devices include `gpio-keys` and
`rotary`; doctor has no FAIL lines.

## 4. Input and UI checks

```sh
evtest
# select the gpio-keys device and press 1 2 3 4, Dial, Back, M:
# expect KEY_1..KEY_4, KEY_ENTER, KEY_ESC, KEY_M down/up events.
# select the rotary device and turn the wheel:
# expect REL_HWHEEL events. Press Ctrl+C to exit between devices.
```

Manual checks with the screen:

1. Home, Chat, Face, and Settings presets switch tabs; active tab is visible.
2. Wheel scrolls lists; in Settings and dialogs it moves the focus ring.
3. Dial selects focused controls; outside dialogs it starts/ends a call.
4. Back closes dialogs, ends a call, or returns Home; hold Back returns Home
   and keeps a call active.
5. Mute short toggles mute (mic level goes to zero); hold during a call gives
   temporary mute; hold outside a call opens Quick Settings.
6. Preset holds: 1 Quick Actions, 2 latest reply, 3 Ambient, 4 Quick Settings.
7. First boot opens the setup wizard at Welcome; skip a step, restart the
   daemon, and confirm it resumes. Finish the tour and replay it from Setup &
   help. Open Control Legend from the rail footer and check all three tabs.
8. Open Output picker from Home speaker card, Settings, and Quick Settings.

Stop if any key sticks, double-fires, or the UI freezes.

## 5. Output picker, volume, and speaker test

With no speaker selected, open Output picker: Auto and Captions only are
listed; Test these speakers reports “Captions only — connect a speaker.”
Scan/Refresh states must not block the UI.

After a speaker is connected (Section 6):

1. Select the speaker or Auto; confirm it shows “✓ In use”.
2. In Settings set volume to 30%, 60%, and 100%; confirm Quick Settings shows
   the same value after reopening.
3. Tap Test speaker: a 1-second chime plays at that volume; screen reports
   “Speaker ready …”. Confirm the tail is not cut off.
4. Change output to USB DAC (when available) and confirm Bluetooth and USB
   volumes are saved separately.
5. Disconnect the selected speaker: Home card and chip show offline, volume is
   disabled with captions fallback, and Test reports captions only. Reconnect
   and confirm audio returns.

## 6. Bluetooth and Muse pairing

```sh
bluetoothctl show
# expect a controller address and Roles: peripheral
bluetoothctl devices
aplay -L | grep bluealsa
```

1. Put the Bluetooth speaker in pairing mode. Settings → Bluetooth speaker →
   Scan for speakers. While scanning, confirm Scan changes to Stop and stopping
   it reports the result. Let one full 8-second scan finish and confirm the
   count message.
2. Pick a speaker and Pair & use (or Connect). Confirm the row shows Connected
   and output shows the speaker.
3. Play reply audio and the test chime. Confirm audio comes from the speaker
   and captions stream on screen.
4. Disconnect the speaker. Keep the selected output saved; confirm offline
   caption fallback. Reconnect from the picker or Bluetooth card.
5. Alias and forget: set an alias with
   `curl -s -X POST http://127.0.0.1:8787/api/action -H 'Content-Type: application/json' -d '{"action":"rename_bluetooth","mac":"AA:BB:CC:DD:EE:FF","name":"Desk Speaker"}'`
   and confirm it appears in lists after restart. Tap Forget twice (second tap
   says Confirm forget) and confirm the device leaves the list and a matching
   saved output becomes Auto. Rename text entry in the UI is still a gap.
6. Pair Muse: `musething-setup --sdk-token 'mgst_…'` (token from
   gadgets.muse.ai), then Settings → Muse pairing → Pair with Muse. Confirm
   the Muse app sees `MuseGadgetXXXXXX`, pairing finishes, and Home shows
   Paired.
7. With the speaker connected, repeat Muse pairing or reconnect the speaker
   and play a call reply. Confirm BLE pairing and A2DP coexist; check
   `journalctl -u bluetooth -u bluealsa -u musethingd -b --no-pager | tail -100`
   for errors. If BLE peripheral pairing fails, use the pairing fallback in
   `docs/carthing-ecosystem.md`.
8. Toggle the speaker off during a reply: the call continues with captions and
   a warning; Home shows the speaker offline. Turn it on, reconnect, and
   confirm audio returns.
9. Reboot with the speaker available: confirm auto-reconnect behavior, or log
   that it did not reconnect and capture logs.

## 7. USB DAC and host mode

Requires a powered OTG hub, USB Ethernet adapter (for Muse cloud), and USB DAC.

```sh
superbird-usb-role persist host
reboot
# SSH over USB gadget is gone now; use UART or USB Ethernet DHCP address.
aplay -l
lsusb
ip -br addr
```

On the device after host-mode boot: select the DAC (or Auto) in Output picker,
confirm DAC row and volume, play test chime and a reply, then unplug the DAC
during a reply. Expect captions fallback with warning and offline USB state.
Plug it back in and confirm it returns.

Return to device mode when done (UART or USB Ethernet SSH):

```sh
superbird-usb-role persist device
reboot
```

Expected: `ssh root@musething.local` works again; settings persist.

## 8. Muse cloud call and call lifecycle

1. Open Home; confirm Muse is Paired and network chip is online.
2. Press Dial (or Start conversation). Check orb goes listening and logs show
   a voice session / `VoiceCall` start.
3. Ask a test question; confirm reply caption streams with Live tag and
   appears in Chat. With a speaker selected, confirm audio plays.
4. Press Mute; confirm mic level zeroes and orb/sub shows muted. Unmute.
5. Set Quiet-call timeout to 30 s in Settings, start a call, stay silent for
   30 s, and confirm the call ends with the quiet-pause reason.
6. Start a second call and end it with Dial or Back; confirm reuse and clean
   state.

## 9. Persistence and OTA

Persistence: reboot; confirm pairing, settings, output choice, volume, alias
list, and onboarding state match. Check `/var/lib/musething/settings.json` mode
`600`.

OTA: the UI does not yet expose updates. Use the BSP SWUpdate path with the
matching image payload (`musething-update-dev-superbird.swu` for dev first).
Record current slot, install result, reboot result, and rollback result. Do
not test OTA in host mode or with a failing speaker.

## 10. Rollback

- If role switch breaks access: UART login, `superbird-usb-role persist device`,
  reboot.
- If an OTA or image fails to boot: enter maskrom (hold presets 1+4 while
  plugging USB) and reflash the last good flashthing zip. On Windows, use
  Section 2.3, 2.4, or 2.6 and detach `usbipd` before checking USB networking.
- Keep stock firmware and the last good dev/prod zip available before testing.

## Evidence table

Fill this in for the actual run. Save logs outside `docs/` (for example in
`.run/evidence/<date>/`) or attach paths in the PR/notes. Files under `docs/`
are published to GitHub Pages.

| Check | Command / action | Expected | Result | Log path |
| --- | --- | --- | --- | --- |
| Build preflight | `scripts/build-preflight.sh --checks` | exit 0 | | |
| Image build | `just build` | all targets built | | |
| Rootfs headroom | build size report | fits 516 MiB slot | | |
| Kernel config | grep built `.config` | both options `=y` | | |
| Flash dev image (Linux) | Section 2.2: `flashthing-cli …dev…zip` | boots | | |
| Windows native flashing | Section 2.3: `flashthing-cli $env:USERPROFILE\Downloads\musething-dev-image-superbird-flashthing.zip` | prints `done!`; device boots | | |
| WSL2 USB flashing | Section 2.4: PowerShell `usbipd bind --busid <BUSID>` once, then `usbipd attach --wsl --busid <BUSID> --auto-attach`; Ubuntu `flashthing-cli …dev…zip`; PowerShell `usbipd detach --busid <BUSID>` if still attached | prints `done!`; device boots | | |
| Windows USB networking | Section 2.5: `Get-NetAdapter`; `ipconfig`; `ssh root@musething.local` | USB Ethernet adapter gets an IP; SSH works via `musething.local` or its IP | | |
| Browser flasher | Section 2.6.1 on Windows; record in Section 2.6.2 | flashes dev zip; boots; doctor passes | Pending | |
| Browser flasher token field | Section 2.6.1 step 3 and step 8 | `musething-setup --show` shows token present; staged block erased | Pending | |
| Service health | `systemctl status …` | active | | |
| Doctor | `musething-doctor` | no FAIL | | |
| Panel/touch | visual/tap check | 800x480, taps work | | |
| Input codes | `evtest` | keys/wheel correct | | |
| Hold gestures | manual | no stuck/double fire | | |
| Setup/legend | manual | resume/replay/tabs work | | |
| Output picker | manual | states and offline copy | | |
| Volume memory | manual | BT/USB separate | | |
| Test chime | Test speaker | full 1 s at saved volume | | |
| Bluetooth pair/play | manual | audio + captions | | |
| Bluetooth disconnect | manual | offline fallback | | |
| Scan stop | manual | stops and reports | | |
| BLE + A2DP | pair/reply | both coexist | | |
| USB DAC host mode | manual | audio + unplug fallback | | |
| Muse cloud call | manual | captions/audio/reply | | |
| Idle timeout | manual 30 s | ends quietly | | |
| Persistence | reboot | state kept | | |
| OTA | BSP SWUpdate | installs/boots | | |
| Rollback | role/flash recovery | access restored | | |

## Stop conditions

- Headroom check fails or kernel config lacks the two USB options: fix the
  build before flashing.
- Dev image does not boot, show the display, or allow SSH/UART: stop and capture
  serial boot logs; do not flash prod.
- Bluetooth controller has no peripheral role or BlueALSA PCM: stop and capture
  `bluetoothctl show`, `systemctl status bluetooth bluealsa`, and journal logs.
- USB role switch fails or loses recovery access: stop, use UART to restore
  device mode, do not continue OTA.
- Device overheats, reboots, or browns out: power off and fix power supply/hub
  before more tests.
