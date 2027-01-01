# Muse Thing

Custom firmware and faceplate for the **Spotify Car Thing** (Amlogic S905D2,
codename Superbird). It replaces the Spotify firmware with a standalone Muse
voice gadget built on the official
[Muse Gadget SDK](https://github.com/facebookincubator/muse-gadget-sdk).

Muse Thing is a Python daemon, a local 800×480 kiosk faceplate, and a Yocto
layer on top of [yocto-superbird](https://github.com/JoeyEamigh/yocto-superbird).
[docs/carthing-ecosystem.md](docs/carthing-ecosystem.md) lists the existing
Car Thing SDKs and code I surveyed, the hardware fit with the Muse SDK, and the
exact build dependency chain. No public project found so far runs the Muse
Gadget SDK on a Car Thing.

![Home screen](docs/screenshots/home.png)

| Faceplate | Chat | Settings |
| --- | --- | --- |
| ![Faceplate](docs/screenshots/face.png) | ![Chat](docs/screenshots/chat.png) | ![Settings](docs/screenshots/settings.png) |

*Screenshots come from the desktop simulator at the Car Thing's 800×480 logical
resolution.*

## What it does

- **New faceplate and dashboard.** Home, Chat, Face, and Settings screens with a
  phase-colored animated orb (idle, listening, thinking, speaking, muted), live
  clock, network/mic/speaker chips, mic level meter, pairing status, and system
  facts.
- **Avatar text captions first.** Muse's reply streams as a live caption under
  the Avatar on Face and Home, with Live and Interrupted tags. Chat keeps the
  full transcript. Captions need no speaker, so they work in device mode.
- **Muse voice calls.** Real backend follows the SDK's voice-only flow: read the
  saved pairing, look up the one leased Muse VM, open a `LinkSession`, run
  `VoiceCall` in half-duplex mode with live microphone frames.
- **Car Thing microphones.** Reads the 4-channel PDM array (`arecord` at
  16 kHz), downmixes to mono, applies gain, resamples to 24 kHz, and sends
  40 ms PCM16 frames to the SDK.
- **Speaker audio with caption fallback.** Reply PCM can play on a paired
  Bluetooth A2DP speaker or headphones (through BlueALSA), or on a USB DAC,
  using `aplay`. Captions always stream on the Avatar. If no speaker is
  selected, Bluetooth is unavailable or disconnected, or playback fails, the
  call continues with captions only.
- **Output picker, volume, and speaker test.** Pick Auto, Captions only, USB/ALSA
  devices with full names and `plughw` ids, or Bluetooth speakers with state and
  MAC tail. Volume is saved per output type (Bluetooth vs USB) in 10% steps in
  Settings and Quick Settings. “Test these speakers” plays a generated 1-second
  chime at the saved volume, or reports “Captions only — connect a speaker.”
  A selected Bluetooth speaker that disconnects shows offline with captions
  fallback; Auto skips it. Scan and Refresh devices sit in the picker.
- **Bluetooth speaker setup.** Settings → Bluetooth speaker scans, pairs, trusts,
  connects, disconnects, and forgets A2DP speakers over BlueZ/D-Bus. The speaker
  choice is saved as `bt:AA:BB:CC:DD:EE:FF`; auto prefers a connected Bluetooth
  speaker, then a USB DAC, then card 0. Connected rows offer Disconnect and the
  selected row offers Test. Scan toggles to Stop scan. Forget asks for a second
  tap. The last speaker auto-reconnects on boot when output is Auto or that
  speaker. Paired non-speaker devices show a phone-audio hint. Rename is
  available through the API until an on-screen text input exists.
- **Optional wake word.** Settings → Conversation turns on local “Hey Muse”
  listening. The detector runs on the device and waiting audio stays local; a
  wake opens a call with up to 1 s of pre-roll. A wake-started call with no
  speech stops after 5 s; after speech, the quiet-call timeout ends the call.
  Detection pauses during every call and resumes when the call ends. Wake is
  off by default. `low`, `default`, and `high` sensitivity are selectable.
- **Diagnostics and device doctor.** Settings → Hardware & system → Open
  diagnostics shows daemon, system, build identity, microphone, speaker,
  Bluetooth, network, Muse, wake word, and input facts. On the device, `musething-doctor` prints
  checks with pass, warn, fail, or skip status for Python imports, tools,
  services, kernel options, input devices, ALSA, BlueALSA, wake-word library,
  state permissions, and API health. `--json` gives machine-readable output.
- **Hardware controls.** Grabs the `gpio-keys` and `rotary` evdev devices, so
  buttons and wheel work even while Chromium owns the touchscreen. Touch goes to
  Chromium as usual.
- **Mute.** The mute key (or the UI) zeros the microphone stream immediately and
  shows a muted orb and notice.
- **Setup wizard and Control Legend.** First boot auto-opens a 6-step setup
  guide (welcome, network, SDK token, Muse pairing, speaker, control tour).
  Close it and it resumes at the same step next boot; use “I’ll explore first”
  or Settings → Setup & help to run or replay it. The tabbed Control Legend
  lists Buttons, Wheel & touch, and Status & icons, and opens from the rail
  footer, Face hints, Controls card, Preset 2 long press, and Help card.
- **Pairing in Settings.** Opens the SDK's BLE pairing window and reports its
  state in the UI. The SDK token is stored separately with a small setup helper.
- **Simulator.** `--sim` runs the whole stack on a laptop with a fake Muse
  backend, synthetic microphone, and keyboard controls.

## Status and limits

**Read this before flashing.**

- The host tests, web faceplate, and simulator have been exercised. **The Yocto
  image has not been built in this workspace** (no Docker/kas/bitbake here), and
  **nothing has been tested on Car Thing hardware**. Boot, panel rotation, touch,
  evdev grab, microphones, USB DAC playback, Bluetooth pairing, Bluetooth A2DP
  playback, and OTA are unverified on device. The real BlueZ D-Bus backend was
  only syntax-checked on this host (no D-Bus, `dbus`, or `gi` modules here); its
  controller is tested with a fake backend.
- **Car Thing has no speaker.** The device tree disables the analog codec.
  Captions work in device mode. For sound, connect a Bluetooth A2DP speaker or
  use a USB DAC in USB host mode. The image adds BlueALSA for Bluetooth audio,
  but A2DP playback and BLE Muse pairing sharing the same radio are unverified on
  hardware.
- **The single USB-C port is shared between power, gadget network, and host
  mode.** In device role the port runs the BSP CDC-NCM gadget (`uncm*`) for SSH
  and network, but cannot host a DAC; a Bluetooth speaker can provide sound at
  the same time. In host role a USB DAC (and a USB Ethernet adapter) can work,
  but the gadget network and USB SSH go away. Host mode needs a **powered OTG
  hub** because the port is also the power input.
- **Setup wizard hardware steps are not verified.** The Control Legend and setup
  wizard are host-tested and simulator-checked. The wizard shows live network,
  token, pairing, and speaker state, with simulator copy where no hardware
  exists. Real Bluetooth pairing, BLE naming, and speaker selection from inside
  the wizard still need hardware validation.
- **Volume, speaker test, and disconnect are host-tested.** Volume memory,
  generated chime audio, offline fallback, and disconnect use fake backends and
  simulator copy. The test chime through `aplay`, real output volume, and BlueZ
  `Disconnect` behavior still need hardware validation.
- **Hardware prep is ready, but not run on device.** The build/flash/validation
  steps live in
  [docs/hardware-validation-runbook.md](docs/hardware-validation-runbook.md),
  the task list lives in
  [docs/muse-thing-followups.md](docs/muse-thing-followups.md), and
  `scripts/build-preflight.sh` checks the build host. Real Forget, auto-reconnect,
  and rename behavior still need BlueZ testing.
- **Key timing is not hardware-verified.** Key down/up, hold tracking, overlays,
  and wheel/Dial focus are tested on the host and in the simulator. Real evdev
  repeat behavior, long-press comfort, and wheel detent feel are unverified on
  Car Thing hardware.
- **Wake word is implemented but not hardware-verified.** The `musegadget`
  recipe now builds the SDK's pinned native `libmuse_wakeword.so` and installs
  it to `/usr/lib/musegadget/`; the Yocto build and the detector on Car Thing
  microphones were not run here. The SDK model was measured on synthetic
  voices, so expect some false wakes and test sensitivity on the device. Without
  the library, Settings reports the wake word as unavailable; dial, Back, and
  the UI still start and end calls.
- **No on-screen keyboard.** The faceplate has no text inputs. Add the SDK token
  in the web flasher's optional Muse SDK token field, or write it from a shell
  with `musething-setup`.
- The real Muse backend is checked against the pinned SDK by host contract
  tests (including Python 3.14), but it was not run against Muse cloud from
  this workspace (no token or pairing) or on Car Thing hardware. BLE pairing on
  the device is the largest unknown; a paired state from another Linux host can
  be transplanted (see `docs/carthing-ecosystem.md`).
- Do not run Spotify's stock firmware and this image expecting stock features.
  Flashing replaces the stock rootfs. Keep a way to reflash.

## Roadmap

- **Now: captions plus speaker audio.** Muse's words always stream as live text
  under the Avatar on Face and Home, and Chat keeps the full transcript. Reply
  audio can play on a Bluetooth A2DP speaker or a USB DAC. Captions stay as the
  fallback.
- **Next: hardware checks for Bluetooth audio.** Verify the BlueALSA package and
  A2DP source playback on the Car Thing radio, then verify BLE Muse pairing and
  classic A2DP work together, and check the optional local wake-word detector
  on the device microphones.

## Repository layout

```text
musething/                 Python daemon, audio, input, voice backends, HTTP/SSE server
web/                       Faceplate: index.html, style.css, app.js, favicon.svg
tests/                     Host tests; test_sdk_contract.py needs the Muse SDK
meta-muse-thing/           Yocto layer: distro, musegadget + musething recipes,
                           kernel USB-audio fragment, images, packagegroups, OTA
kas/musething.yml          kas manifest pinned to yocto-superbird
scripts/sdk-check.sh       Builds the pinned SDK in a venv; runs contract tests
scripts/build-preflight.sh Checks build host tools and optional fast checks
Justfile                   sim, test, flasher-test, sdk-check, check, preflight,
                           doctor, build, shell, flash helpers
scripts/check-flashable-zip.mjs  Validate a FlashThing ZIP and token staging step
scripts/setup-ci-runner.sh Check or install self-hosted release runner tools
scripts/setup-podman-runner.ps1  Windows: install Podman and start a runner container
scripts/start-flasher.ps1  Windows: serve flasher on localhost, check device, open browser
scripts/flash-windows.ps1  Windows: flash an image ZIP with flashthing-cli
scripts/build-windows.ps1  Windows: build with local Podman or GitHub Actions
scripts/serve-flasher.mjs  Local static flasher server for docs/
scripts/test-release-workflow.py  Stub tests for release workflow logic and inputs
.github/workflows/pages.yml Publish docs/ to GitHub Pages on branch push and release changes
.github/workflows/dev-image-release.yml Build images and publish a GitHub Release
.github/workflows/ci.yml  Host tests, shell syntax, and actionlint checks
docs/screenshots/          Simulator screenshots at 800×480
docs/flasher/              Static FlashThing WebUSB flasher page for GitHub Pages
docs/hardware-validation-runbook.md  Build, flash, device checks, evidence table
docs/muse-thing-followups.md         Ranked task tracker and prep status
docs/release-pipeline-spec.md        Release pipeline follow-up spec and status
docs/carthing-ecosystem.md Existing Car Thing code, hardware fit, SDK build chain
docs/muse-thing-experience-spec.md   Complete end-to-end experience spec (Round 1, target)
docs/muse-thing-charm-brainstorm.md  Round 2 Muse charm and gadget opportunity brainstorm
```

## Try it on a computer (simulator)

Requires Python 3.10+ and Node only for the JS syntax check and flasher ZIP
tests. The default host suite uses no pip packages. The optional release
workflow checks need PyYAML; CI installs it.

```bash
python3 -m musething --sim --host 0.0.0.0 --port 3000
```

Open `http://127.0.0.1:3000/`. By default the simulator stores state in
`.run/state/settings.json`. It shows **Simulator** chips on screen.

Simulator keyboard controls (mouse/touch work too):

| Key | Action |
| --- | --- |
| `1` `2` `3` `4` | Presets: Home, Chat, Face, Settings. Hold for Quick Actions, latest reply, Ambient, Quick Settings |
| Arrow keys | Scroll, or move the focus ring in Settings and dialogs |
| Space or Enter | Select the focused control; otherwise start or end a conversation. Hold for global talk/end |
| `M` | Mute or unmute. Hold during a call for temporary mute; hold outside a call for Quick Settings |
| Backspace or Esc | Close a dialog, end a call, or go Home. Hold to go Home and keep a call active |

Key down and key up are sent to the daemon, so hold and long-press actions
match the physical controls. Press and release quickly for a short press. On a
fresh state directory the setup wizard opens on boot; close it or choose “I’ll
explore first”, then find it again in Settings → Setup & help.

The fake backend cycles through demo answers: it listens for about 1.5 s, thinks
for 0.8 s, streams the reply as text, and then waits for the next turn.

## Hardware controls

| Car Thing control | Linux input | muse-thing behavior |
| --- | --- | --- |
| Preset 1–4 short | `KEY_1`–`KEY_4` down + up | Open Home, Chat, Face, Settings (closes any open dialog) |
| Preset 1–4 hold | `KEY_1`–`KEY_4` (750 ms) | 1 Quick Actions · 2 Jump to latest reply · 3 Ambient · 4 Quick Settings |
| Scroll wheel | `REL_HWHEEL` | Scroll, or move focus in Settings and dialogs |
| Dial short | `KEY_ENTER` down + up | Select the focused Settings or dialog control; otherwise start or end a conversation |
| Dial hold | `KEY_ENTER` (750 ms) | Talk or end from any screen when no dialog is open; in a dialog, select the focused control |
| Back short | `KEY_ESC` down + up | Close a dialog, end an active call, or go Home |
| Back hold | `KEY_ESC` (750 ms) | Close any dialog and go Home; an active call stays active |
| Mute short | `KEY_M` down + up | Toggle microphone mute; muted frames are zeroed |
| Mute hold | `KEY_M` (750 ms) | In a call, temporary mute while held; outside a call, open Quick Settings |
| Touch | Chromium | Tap controls; tapping a Settings or dialog control also moves the focus ring |

Tap the rail footer hint, the Face hints, or the Controls card to open the
Control Legend. It has three tabs: Buttons, Wheel & touch, and Status & icons.
The setup wizard auto-opens on first boot when onboarding is incomplete, resumes
at the saved step after a restart, and finishes from the Control tour. In a
dialog, the wheel moves focus and Dial selects; setup steps show live daemon
state and simulator copy where the simulator has no hardware.

The daemon opens the evdev devices named `gpio-keys` (or compatible) and
`rotary`, and grabs them exclusively (`EVIOCGRAB`). If a device is missing, the
daemon keeps running and reports what it found in Settings → Hardware & system.
The input reader sends key down and key up events; repeated key-down events are
ignored so one physical press is one gesture. Key timing and hold behavior are
host-tested and simulator-checked; real Car Thing key repeat and comfort of the
750 ms threshold still need hardware validation.

The panel is a 480×800 portrait display rotated to 800×480 by Weston. The UI
canvas is fixed at 800×480 and scaled to fill the viewport.

## Audio and network on the real device

**Microphones.** The BSP ships the PDM capture routing in
`/etc/asound.state`. Muse Thing runs:

```text
arecord -q -t raw -f S32_LE -D hw:0,0 -c 4 -r 16000
  -> average 4 channels -> float mono
  -> microphone gain (0/6/12/18 dB)
  -> linear 16 kHz -> 24 kHz resampler
  -> 40 ms / 1920-byte PCM16 frames -> Muse SDK
```

Change gain, VAD threshold, idle timeout, and speaker device in Settings. The
mic level meter shows the pre-VAD level; mute writes silent frames.

**Speaker output.** There is no internal speaker, so replies always show as
Avatar text captions. For sound, pick a Bluetooth speaker, a USB DAC, or leave
the Speaker row on **auto**. Auto prefers a connected Bluetooth speaker, then a
playback card that is not card 0 (USB DAC), then card 0, then captions only.
Paired but disconnected Bluetooth speakers are skipped by auto.

Bluetooth playback uses BlueALSA. The image runs `bluealsa.service` with its
pinned default profiles, which include A2DP source (`-p a2dp-source`). Car Thing
is the A2DP source and streams audio to the speaker or headphones. Muse Thing
talks to BlueZ over the system D-Bus to scan, pair, trust, and connect the
speaker; pairing uses a temporary `NoInputNoOutput` agent for Just Works
devices. The saved output id `bt:AA:BB:CC:DD:EE:FF` maps to the ALSA PCM
`bluealsa:DEV=AA:BB:CC:DD:EE:FF,PROFILE=a2dp`, played through `aplay` (160 ms
buffer / 40 ms period).

Captions are always the fallback. A selected Bluetooth speaker that is not
connected uses `NullOutput`, so captions appear without delay. If a connected
speaker fails mid-reply, `aplay` stops, the call continues with captions, and
the UI shows a warning. A missing `aplay` or missing DAC behaves the same way.

To use a Bluetooth speaker:

1. Put the speaker in Bluetooth pairing mode.
2. Open **Settings → Bluetooth speaker** and tap **Scan for speakers** (about
   8 seconds).
3. Tap **Pair & use** for a new speaker, **Connect** for a paired speaker, or
   **Use** for a connected speaker. Muse Thing saves `bt:MAC` as the output.
4. Scanning and connecting are blocked during a call and while the Muse pairing
   window is open.

Headless fallback over SSH using `bluetoothctl`:

```text
power on
scan on
pair AA:BB:CC:DD:EE:FF
trust AA:BB:CC:DD:EE:FF
connect AA:BB:CC:DD:EE:FF
quit
```

Then tap **Scan for speakers** in Settings (or restart `musethingd`) so the
daemon lists the speaker. Check `systemctl status bluetooth bluealsa musethingd`
and `aplay -L | grep bluealsa` on the device.

To use a USB DAC:

1. Connect a **powered OTG hub** with the USB DAC (and a USB Ethernet adapter if
   you need internet).
2. Over SSH or UART: `superbird-usb-role persist host`, then reboot.
3. Muse Thing detects the playback device. Select it in Settings if you do not
   want auto.

To return to USB gadget networking and SSH over USB:
`superbird-usb-role persist device`, then reboot. A Bluetooth speaker works in
device mode, so you can keep USB networking and still have sound.

**Network.** Muse calls need outbound HTTPS and WebSocket access.

- **Device mode (default).** The USB-C port exposes a CDC-NCM network
  (`musething.local` or `musething-<serial>.local`). Enable internet sharing on
  the host for that USB interface so the Car Thing gets a default route. This
  mode cannot host a USB DAC, so replies use captions or a Bluetooth speaker.
- **Host mode.** The image adds DHCP on USB Ethernet adapters (`en*`, `eth*`,
  `usb*`) via `20-musething-usb-ethernet.network`, plus the BSP USB host
  network modules. Plug a USB Ethernet adapter into the powered hub for Muse
  cloud access while a USB DAC handles sound. SSH over the USB gadget network is
  unavailable; use UART or the USB Ethernet network.

## Muse setup (SDK token and pairing)

Every Muse gadget needs an SDK token from
[gadgets.muse.ai](https://gadgets.muse.ai/settings/sdk-tokens) and pairing with
the Muse app on a phone.

1. Add the token during the browser flash, or store it on the device.

   - **During a browser flash:** paste the token into the flasher's optional
     **Muse SDK token (API key)** field before flashing. The page adds a 4 KiB
     token block to the image, and `musething-import-token.service` imports it
     into `/var/lib/musegadget/sdk_token` on first boot, then erases the block.
   - **On the device (SSH over USB in device mode, or UART):**

     ```sh
     musething-setup --sdk-token mgst_...
     # or read it from a file
     musething-setup --sdk-token-file /tmp/token
     musething-setup --show
     ```

   The helper validates the token, writes it atomically to
   `/var/lib/musegadget/sdk_token` with mode 0600, and never prints it. The same
   directory holds the SDK pairing store. Override the directory with
   `MUSEGADGET_STATE_DIR` for testing. The token is never stored in this repo or
   persisted by the faceplate UI. The web flasher keeps it only in the page
   memory, clears the field after a successful flash, and never logs it.

2. Restart the daemon (`systemctl restart musethingd`) if it is already running,
   then open **Settings → Muse pairing → Pair with Muse**. Muse Thing opens a
   five-minute BLE window using BlueZ/D-Bus.
3. In the Muse app, add the gadget shown on screen and finish pairing.
4. **Home** shows **Paired** and the device id. Press the dial to start a call.

Troubleshooting:

- `musething-setup --show` prints token presence and whether a saved pairing is
  found, without secrets.
- If the daemon reports `not_paired`, pair again from Settings.
- Pairing uses the BSP's Bluetooth bring-up; check `bluetoothctl` and
  `systemctl status bluetooth bluealsa musethingd` over SSH.
- The **Pair with Muse** button needs an SDK token first. Pairing is simulated
  in `--sim`.
- BLE peripheral pairing on Car Thing hardware is not verified yet. If the Muse
  app cannot find the device, pair once on another Linux host with Bluetooth LE
  and copy the SDK state; see
  [Pairing fallback](docs/carthing-ecosystem.md#pairing-fallback).

## Build and flash the firmware

The layer follows the `yocto-superbird` kiosk example. Prerequisites on the
build host: Docker or Podman, `kas` (with `kas-container`), `just` (optional),
and `flashthing-cli` for flashing.

```bash
scripts/build-preflight.sh --checks   # check host tools and fast tests
just build                # kas-container build kas/musething.yml
# or directly:
kas-container build kas/musething.yml
```

### Windows laptop quick start

Run these from the repository root in Windows PowerShell 5.1 or newer. They
are new and were checked with PowerShell 7 mocks in this workspace, not on a
real Windows laptop with a Car Thing.

For a scripted flasher check, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\test-browser-flasher.ps1
```

It finds or downloads the latest dev ZIP and release manifest, starts the local
flasher, opens Chrome or Edge, checks the latest-release card, checksum block,
and token field, then flashes and checks the token import over SSH after first
boot. You still paste the token, enter maskrom mode, and choose the device in
the browser USB dialogs. Add `-ZipPath <zip>` for a local ZIP,
`-LatestManifest <path>` to skip the GitHub lookup, `-TokenFile <path>` to skip
the hidden token prompt, or `-ChecksOnly` to stop before flashing.

1. **Serve the web flasher and open it.** Plug in the Car Thing in maskrom
   mode (hold presets 1 and 4 while plugging in USB) and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1
   ```

   The script checks for `1b8e:c003`, serves `docs/` at
   `http://localhost:8000/flasher/` with Node.js or a built-in PowerShell
   server, and opens Chrome or Edge. Select a local image ZIP in the page,
   verify its checksum, and click **Flash Car Thing**. Add `-Port 8010` for a
   different port, `-NoOpen` to skip opening a browser, or `-ZipPath <zip>` to
   print a ZIP path and SHA-256. Press Ctrl+C to stop the server.
2. **Get an image ZIP if you do not have one.** Run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\build-windows.ps1
   ```

   With Podman installed, auto mode runs the Siemens kas 5.5 container directly
   (`podman run ... kas build`) with no nested containers. Without Podman it
   uses GitHub Actions through `gh`. If `gh` is missing or not logged in, it
   downloads the latest dev image ZIP and `.sha256` from GitHub Releases,
   verifies the checksum, and opens the workflow page only if that download
   fails. Use `-Method podman`, `-Method github`, `-ReleaseSet dev|prod|all`,
   `-Tag <tag>`, `-DryRun` (print the Podman command, or skip publish on
   GitHub), or `-CleanBuild`. A local build needs about 50 GiB free and
   16 GiB RAM and can take hours. To verify the no-`gh` fallback in Windows
   PowerShell 5.1, follow the short
   [Windows fallback check](docs/hardware-validation-runbook.md#13-build-or-download-an-image-from-windows).
3. **Flash with the command-line flasher instead.** Run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\flash-windows.ps1
   ```

   It finds the newest ZIP in `build` or Downloads (or uses `-ZipPath`),
   checks its SHA-256, waits up to 60 seconds for maskrom mode, and runs
   `flashthing-cli`. Use `-InstallCli` to run `cargo install flashthing-cli`,
   or `-DryRun` to print the command without flashing.

### Get a flashable image from GitHub Releases (no local build)

The workflow `.github/workflows/dev-image-release.yml` builds selected images
and attaches them to a GitHub Release. By default it builds only
`musething-dev-image`. A manual run can also choose `prod`, or `all` to build
both first-flash ZIPs plus all four OTA `.swu` files. Download a ZIP from
[Releases](https://github.com/jozefaz/muse-thing/releases) and select it in the
browser flasher.

Run it from **Actions → Build images and publish release → Run workflow** and
enter a release tag such as `dev-image-2027-01-15`, or push a tag that starts
with `dev-image-`. Inputs: **release set** (`dev`, `prod`, or `all`),
**prerelease** (on by default), **dry run** (build and validate, skip
publish), **clean build** (delete `build/` before building), and optional
**hardware verification** plus an HTTPS evidence URL. Tag pushes build `dev`
only. A re-run with the same tag on the same commit replaces the release files;
a tag that points to a different commit is rejected, so use a new tag.

The workflow has two jobs. The build job checks each ZIP with `unzip -t` and
`scripts/check-flashable-zip.mjs` (flash metadata plus a token-block staging
test with a dummy token), rejects OTA files that are missing, and uploads the
release files as an artifact. The short publish job can be re-run alone from
**Re-run failed jobs**. It rechecks every `.sha256`, rejects a tag on another
commit (and stops when GitHub tag lookup fails), removes stale release assets
on an update, writes a manifest per image and release notes with changes since
the previous release, attests the release files with a GitHub artifact
attestation, and creates or updates the Release. Files include the ZIPs, OTA
`.swu` files, `.sha256` files, and `musething-{dev,prod}-image-manifest.json`.
Release notes include the `gh attestation verify <file> --repo <owner>/<repo>`
command. The build job writes the build tag, commit, and run link into
`/etc/musething-build.json`; Settings and Diagnostics show it.

Runner limits: the default `ubuntu-latest` runner has 4 vCPU, 16 GB RAM,
14 GB SSD, and a 6-hour job limit. A clean build needs about 50 GiB of free
disk and 16 GB of RAM, and it can take hours. The workflow frees unused
preinstalled tools, stops early if free disk is below 50 GiB, and sets a
12-hour timeout, but the default runner can still run out of disk or time. To
use a larger Linux hosted runner (GitHub Team or Enterprise Cloud) or a
self-hosted Linux runner, set the repository variable `MUSETHING_BUILD_RUNNER`
(Settings → Secrets and variables → Actions → Variables) to its runner label.
A self-hosted runner needs Docker or Podman, `curl`, `gh`, Node.js 20 or
newer, `unzip`, `git`, `python3`, and at least 50 GiB of free disk; run
`scripts/setup-ci-runner.sh --install` with sudo to install missing apt
packages and Node.js 22 when needed, then check the host. The workflow also
checks Node.js and the container engine before it starts the build.

On a Windows 11 laptop with WSL 2, run
`powershell -ExecutionPolicy Bypass -File .\scripts\setup-podman-runner.ps1`.
The script checks for Podman. If Podman is missing, it starts installation with
`winget` or the official installer. It then creates a Podman machine when
needed and runs a persistent GitHub Actions runner container named
`musething-github-runner` with the label `musething-yocto`. The script asks for
a GitHub runner registration token from
`Settings → Actions → Runners → New self-hosted runner`; use `-Recreate` to
replace the container, or `-Pat`/`GITHUB_PAT` to create a short-lived token.
Use `-MemoryMb 16384` when the laptop has enough RAM for a clean Yocto build.
The script uses the community `myoung34/github-runner` image. The runner
container does not expose the host Podman socket to jobs; jobs that launch
nested containers, such as the kas image build, need a runner image and
container-engine access configured for that purpose. Optional repository variables `MUSETHING_SSTATE_DIR` and
`MUSETHING_DL_DIR` point BitBake at shared cache directories. See the
[runbook Section 1.2](docs/hardware-validation-runbook.md#12-build-and-publish-the-dev-image-with-github-actions)
for the runner table. This workflow has not run in this workspace; it builds
the same images as a local build, and they are still not verified on hardware.
`hardware_verified` stays false unless a maintainer supplies an HTTPS link to
validation evidence.

For the full bench checklist, evidence table, flash recovery, Bluetooth/USB
checks, and stop conditions, use
[docs/hardware-validation-runbook.md](docs/hardware-validation-runbook.md).
Run `musething-doctor --json` on the device after first boot.

`kas/musething.yml` pins `yocto-superbird` to
`6c72b0afe0c461f5e14b6256d949737f32d74055` and layers `meta-muse-thing` from
this repo. The `musegadget` recipe pins the SDK to
`bbded79c94d50ed3dfe5b0e4bce882c88d849507` (Apache-2.0).

The BSP's pinned wrynose layers already contain every package the SDK needs, so
the layer adds no Python recipes: `python3` 3.14.4, `python3-setuptools-native`
82.0.1 (the SDK needs setuptools 77 or newer), `python3-cryptography` 46.0.5,
`python3-websockets` 16.0 (the SDK needs 15 or newer), `python3-dbus` 1.4.0,
`python3-pygobject` 3.56.1, `bluez5` 5.86, `bluealsa` 4.3.1 (from
meta-openembedded `meta-multimedia` at the pinned commit), `ca-certificates`,
and `alsa-utils-aplay` (which ships both `aplay` and `arecord`), all from the
pinned layers. Host checks on 2026-12-31 built the SDK
wheel with Python 3.14.11 and setuptools 82.0.1, ran 609 upstream SDK tests on
Python 3.14.11, and passed our SDK contract tests. Details and remaining
first-build risks: [docs/carthing-ecosystem.md](docs/carthing-ecosystem.md).

Images and OTA payloads land in `build/tmp/deploy/images/superbird/`:

| Artifact | Contents |
| --- | --- |
| `musething-prod-image-superbird-flashthing.zip` | First flash; ext4 read-only rootfs, Weston kiosk, Chromium faceplate |
| `musething-dev-image-superbird-flashthing.zip` | First flash; squashfs-lz4, Weston desktop + VNC, dev tools |
| `musething-update-{prod,dev}-superbird.swu` | Full image OTA payloads |
| `musething-update-{prod,dev}-delta-superbird.swu` | Delta (zchunk) OTA payloads |

Flash a first-install zip:

```bash
superbird-reboot-to-maskrom     # or hold buttons 1+4 while plugging in USB
flashthing-cli build/tmp/deploy/images/superbird/musething-prod-image-superbird-flashthing.zip
```

`docs/flasher/` is a static browser flasher built on FlashThing WebUSB. The
GitHub Actions workflow in `.github/workflows/pages.yml` publishes `docs/` to
GitHub Pages on every branch push, on release changes, and on manual runs. It
needs no back-end server. Set **Settings → Pages → Build and deployment →
Source** to **GitHub Actions** once. The site redirects from the root to
`/flasher/`. On each deploy, the Pages workflow copies the latest dev image
manifest from Releases to `docs/flasher/latest-dev.json`, so the page can show
the latest tag, version, commit, size, hardware status, download link, and
checksum. The page reads a dev ZIP that you select from Releases or your own
build output, validates its `meta.json`, checks that the referenced payload
files are present, computes the file's SHA-256 in the browser in 4 MiB chunks,
and compares it with a checksum you paste (or take from the latest release
card). A mismatch disables **Flash Car Thing**. It flashes the Car Thing in
maskrom mode from desktop Chrome or Edge.

The page has an optional **Muse SDK token (API key)** field. When filled, it
checks the token format, reads the `env` partition location from the WIC GPT,
and adds one `writeUserArea` step. It needs a mainline `metadataVersion: 2`
WIC image; the prod and dev images use that format. That step writes a 4 KiB token block to the
tail of the `env` partition (free space in the VFAT image). The token stays in
the browser tab and is sent only over USB. It is never uploaded or logged. On
first boot, `musething-import-token.service` runs
`musething-setup --import-flash-token`, saves the token with mode 0600, and
erases the block. A reflash without a token leaves an existing saved token
alone. This path has unit tests but is not yet tested on a Car Thing. Try the
page locally:

```bash
node scripts/serve-flasher.mjs
# or: just flasher-serve
# open http://localhost:8000/flasher/
```

`scripts/serve-flasher.mjs` serves only `docs/`, binds `127.0.0.1`, and sends
`application/wasm` for the FlashThing module. The older
`python3 -m http.server 8000 --directory docs` also works on Linux. On Windows,
run `powershell -ExecutionPolicy Bypass -File .\scripts\start-flasher.ps1` to
start the server, check for maskrom mode, and open Chrome or Edge.

After flashing, the device boots as `musething.local` over USB-CDC-NCM. Connect
with `ssh root@musething.local` (the BSP sets an empty root password on these
images; change it if you expose the device).

### What the layer adds

- `meta-muse-thing/conf/distro/musething.conf`: `musething` distro, hostname,
  mDNS and USB gadget names, kiosk URL `http://127.0.0.1:8787/`.
- `recipes-extended/musegadget/musegadget_0.1.0.bb`: official Python SDK built
  with `python_setuptools_build_meta`, with BlueZ, D-Bus, cryptography, and
  websockets runtime dependencies. It also builds the native Hey Muse detector
  from the pinned SDK's `linux/wakeword/build.sh` and installs
  `libmuse_wakeword.so` to `/usr/lib/musegadget/`. This recipe change is not
  build-tested in this workspace.
- `recipes-extended/musething/musething_0.1.0.bb`: builds from this working tree
  (`externalsrc`), installs Python files to `/usr/lib/musething/musething`, the
  faceplate to `/usr/share/musething/web`, helpers to `/usr/bin` (including
  `musething-doctor`), the `musethingd.service` and
  `musething-import-token.service` units, the Chromium kiosk drop-in, and the
  USB Ethernet network file. Runtime dependencies include `bluealsa`, `python3-dbus`, and
  `python3-pygobject` for Bluetooth speaker control. The service starts after
  and wants `bluealsa.service`; `packagegroup-musething-core` includes
  `bluealsa`.
- `recipes-kernel/linux/linux-superbird_%.bbappend`: adds
  `CONFIG_USB_DWC2_DUAL_ROLE=y` and `CONFIG_SND_USB_AUDIO=y` so host mode and
  USB DACs work.
- `recipes-core/`: prod and dev images, core and dev packagegroups, and four OTA
  wrappers around the BSP's `superbird-bsp-update.inc`.
- `recipes-graphics/chromium-kiosk` uses the BSP recipe unchanged; the drop-in
  makes Chromium wait for `/api/health` before opening the faceplate.

The daemon runs as root because it needs evdev grabs, ALSA, `aplay`/`arecord`,
and BlueZ pairing. Settings live in `/var/lib/musething/settings.json` (0600).

## Daemon and API

```text
python3 -m musething --sim --port 3000 --host 0.0.0.0
python3 -m musething serve                 # device defaults: 127.0.0.1:8787, /var/lib/musething
```

Flags: `--sim`, `--host`, `--port`, `--state-dir`, `--no-probes`,
`--log-level`. Environment: `MUSETHING_HOST`, `MUSETHING_PORT`,
`MUSETHING_STATE_DIR`, `MUSETHING_LOG_LEVEL`, `MUSEGADGET_STATE_DIR`, and
`MUSETHING_URL` for `musething-doctor` API health checks.

The web faceplate and API bind to loopback on the device. To inspect from a
host, tunnel port 8787 over SSH.

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Faceplate (`index.html`, `app.js`, `style.css`, `favicon.svg`) |
| `GET /api/health` | `{ok, service, version, mode, active}` |
| `GET /api/state` | Full snapshot: Muse, pairing, Bluetooth, audio, network, system, settings, transcript |
| `GET /api/events` | SSE stream: initial `state`, then `state`, `meter`, `toast`, `input` events |
| `POST /api/action` | `toggle_call`, `start_call`, `end_call`, `toggle_mute`, `set_mute`, `set_tab`, `set_setting`, `start_pairing`, `scan_bluetooth`, `connect_bluetooth` (`mac`), `refresh`, `open_overlay` (`overlay`), `close_overlay`, `set_focus` (`id`), `setup_start` (optional `step`), `setup_next`, `setup_prev`, `setup_skip`, `setup_finish`, `disconnect_bluetooth` (`mac`), `test_speaker`, `refresh_devices`, `stop_bluetooth_scan`, `forget_bluetooth` (`mac`), `rename_bluetooth` (`mac`, `name`) |
| `POST /api/input` | Simulator only (403 in device mode): `key` (preset/select/back/mute) or `wheel` |

Settings keys and choices: `mic_gain_db` (0, 6, 12, 18), `mic_threshold`
(0, 300, 800), `idle_timeout_s` (30, 60, 90, 180, 300), `output_device`
(`auto`, `none`, a detected `plughw:CARD,DEV`, or `bt:AA:BB:CC:DD:EE:FF`),
`volume_bluetooth` and `volume_device` (0–100 in steps of 10, default 70), and
`output_volume` (sets the active route's saved volume; rejected when captions
only or offline). Onboarding state is persisted as `onboarding_complete`,
`onboarding_step`, and `onboarding_skipped`; these are managed by wizard
actions and rejected by `set_setting`. Bluetooth extras are saved as
`bluetooth_aliases` (MAC to 1–40 character name) and `last_bluetooth_mac`;
`rename_bluetooth` manages the alias, and an empty `name` clears it. Bluetooth
ids are normalized to uppercase. Unknown keys and malformed values are rejected.
State includes
`onboarding` (`complete`,
`step`, `step_index`, `steps`, `total_steps`, `skipped_steps`, `active`) and
`ui` (`overlay`, `focus`, `stack`; overlays include `diagnostics`). Useful
state fields: `bluetooth` (`available`, `problem`,
`scanning`, `busy`, `action`, `pending_mac`, `devices`, `other_paired`,
`error`, `last_message`), and `audio.output` (`selected`, `resolved`, `kind`, `label`,
`error`, `text_only`, `connected`, `devices`, `offline`, `offline_kind`,
`volume_class`, `volume`, `volumes`, `test`). A Bluetooth output that is
selected but disconnected reports `kind: "bluetooth"`, `connected: false`,
`offline: true`, `offline_kind: "bluetooth"`, and `text_only: true`; an
unplugged USB device reports `offline_kind: "usb"`. `audio.output.test` holds
`active`, `status` (`idle`, `playing`, `ok`, `error`, `captions`, `stopped`),
`message`, `route`, `volume`, and `at`.

Call states: `idle` → `starting` → `listening` ↔ `thinking` ↔ `speaking`.
End reasons appear in Chat (`user`, `idle_timeout`, `overall_timeout`,
`remote_end`, `shutdown`, `error`). Partial Muse bubbles are marked interrupted
when playback is flushed.

## Tests and checks

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q musething tests
node --check web/app.js
node --test tests/flasher-zip.test.mjs tests/flasher-core.test.mjs tests/flasher-server.test.mjs
python3 scripts/test-release-workflow.py   # needs PyYAML and node; runs in CI
# Windows PowerShell script tests run when PowerShell 7 (pwsh) is on PATH:
python3 -m unittest tests.test_windows_scripts -v
just sdk-check     # optional: build the pinned SDK in a venv, run contract tests
```

The default host suite uses only the Python standard library. It covers:

- resampling length/frequency/chunk invariance, 4-channel downmix, gain and
  clipping, mic level, and silence;
- output contracts (`NullOutput`, `ResilientOutput` degradation, failed `aplay`,
  simulated mic frames/mute/stop, ALSA and Bluetooth output resolution and auto
  priority, BlueALSA PCM construction, captions-only fallback);
- Bluetooth helpers and controller against a fake BlueZ backend: MAC/id
  normalization, A2DP device filtering and sorting, paired non-audio count,
  refresh, scan, stop scan, pair/trust/connect/forget order, already-connected
  speakers, timeouts, busy guards, unavailable errors, and simulator behavior;
- settings validation and atomic persistence (including canonical `bt:MAC`
  output ids), evdev event decoding, default route and memory parsing, and
  build-info parsing (valid, missing, invalid, and ignored extra fields);
- call lifecycle, streaming transcript, interrupted bubbles, idle/idempotent
  end, mute persistence, settings updates, presets/back/wheel, output failure
  warnings, backend errors, unpaired preflight, Bluetooth routing/fallback,
  connect-save callback, and call/pairing guards on Bluetooth setup;
- setup wizard auto-open, step next/prev, skip, close/resume across restart,
  finish toast, replay, onboarding settings persistence/validation, and
  Control Legend default focus;
- output volume validation and per-route memory, generated test tone length and
  volume scaling, Bluetooth disconnect state/errors/busy guards, offline
  Bluetooth and unplugged USB states, speaker test success/failure/captions/call
  guards, chime stop before a call starts, scan stop, forget, aliases,
  last-speaker auto-reconnect rules, and the paired phone-audio hint;
- doctor parsing, check statuses, JSON output, CLI exit codes, and diagnostics
  overlay default focus;
- avatar caption state: state prompts, mute notice, live streaming, interrupted
  reply, error caption, persistence after a call, and reset for a new call;
- HTTP static serving, actions and validation (including Bluetooth scan/connect/
  disconnect, `bt:MAC` settings, setup wizard actions/step validation, output
  volume, speaker test, and Refresh devices), simulator input,
  SSE state/meter/wheel events, and device-mode rejection of input injection;
- SDK token validation/storage helper, flash-staged token block import and
  clearing, SDK event normalization, hooks, sim status, and pairing
  controller.

`tests/flasher-zip.test.mjs` covers the static flasher ZIP reader: stored and
deflated entries, streaming reads, ZIP64 archives, missing-file errors,
zero-size entries, and checksum and size checks. `tests/flasher-core.test.mjs`
covers `meta.json` validation, FlashThing step rules, step labels, error
messages, progress formatters, token format and block checksums, GPT parsing,
the token flash step, streaming SHA-256, checksum parsing and comparison, and
release manifest validation. `tests/flasher-server.test.mjs` covers the local
flasher server: MIME types including `application/wasm`, redirects, HEAD and
405 responses, path traversal and symlink escape blocking, and directory
indexes.

`tests/test_windows_scripts.py` parses the PowerShell scripts and runs the
Windows launcher, flash, and build flows against mock `podman`, `gh`,
`flashthing-cli`, and Node executables, plus mocked GitHub Releases API and
download responses for the no-`gh` fallback. It needs PowerShell 7 (`pwsh`) on
a POSIX host and is skipped otherwise. It does not test Windows PowerShell 5.1,
a real Podman machine, GitHub API calls, or a real Car Thing.

`tests/test_sdk_contract.py` adds contract tests that run only when
`musegadget` is importable; without the SDK they are skipped. With the SDK they
check the real event classes, the `DeviceDescription` / `LinkSession` /
`VoiceCall` arguments, the output queue protocol, status reading, pairing
preflight, fetch error mapping, transport rejection mapping, and pairing token
checks. On 2026-12-31 the pinned SDK and 609 of its own tests passed on Python
3.14.11 with cryptography 46.0.5 and websockets 16.0.

These tests do not cover Muse cloud calls, the real BlueZ D-Bus backend,
BlueALSA playback, ALSA hardware, evdev devices, Chromium, or a booted image.
The host has no `dbus`, `gi`, or BlueZ service, so `BlueZBackend` was only
syntax-checked and the controller tests use a fake backend.

## Design notes and next steps

- **Voice session:** `RealMuseBackend` mirrors the SDK voice-call flow and the
  user's phone bridge: exactly one leased VM, voice-only `LinkSession`, and
  `VoiceCall(half_duplex=True, idle_timeout=90, overall_timeout=3600)`. It never
  enables verbose `websockets` logging because those logs can include
  authorization headers.
- **Fallback behavior:** audio output failures degrade to text-only; a
  disconnected Bluetooth selection also runs text-only immediately. Captions
  are always produced by the daemon, so they stay on in every case. Missing
  microphones or backend errors end the call with a clear message in Chat.
  Pairing preflight blocks calls when no valid pairing exists, and Bluetooth
  scan/connect is blocked during calls and open Muse pairing windows.
- **Wake word:** `musething/wakeword.py` lazily wraps the SDK's
  `WakeWordDetector` and `WakeWordInput`. The daemon listens while idle, hands
  the admitted pre-roll source to `RealMuseBackend`, and passes
  `speech_timeout=5` with `speech_after_bytes=preroll_bytes` so a false wake
  ends as `no_speech`. `wake_word_enabled` is off by default. The native
  library and real microphone accuracy still need device validation.
- **Pairing window:** the UI closes its window after 300 s; rerun from Settings
  if it expires.
- **First-build risks:** the Yocto metadata has not been compiled with bitbake.
  Package names, Python versions, and the SDK build backend were checked
  against the pinned layers on the host, including the `bluealsa` 4.3.1 recipe
  in meta-multimedia. The main open risks are image size against the 516 MiB
  rootfs, the Rust build of `python3-cryptography`, BlueALSA packaging and
  service startup, kernel config merge warnings, and the unverified BLE pairing
  and A2DP paths. See
  [docs/carthing-ecosystem.md](docs/carthing-ecosystem.md).

## License

MIT for this repository (see `LICENSE`). The Muse Gadget SDK is Apache-2.0 and
is fetched by the Yocto build, not vendored here. `yocto-superbird` and its
upstream layers keep their own licenses.
