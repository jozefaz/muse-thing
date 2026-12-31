# Car Thing code, SDKs, and the Muse Gadget SDK

Survey date: 2026-12-31. Pins are the ones in `kas/musething.yml` and
`meta-muse-thing/recipes-extended/musegadget/musegadget_0.1.0.bb`.

## Short answer

No public project found on 2026-12-31 runs the
[Muse Gadget SDK](https://github.com/facebookincubator/muse-gadget-sdk) on a
Spotify Car Thing. The official Linux SDK targets Raspberry Pi boards and other
Linux computers with Bluetooth LE, Python 3.9 or later, BlueZ, and D-Bus. It has
no Car Thing profile. Muse Thing is the glue: the SDK is built from source as a
package in the Car Thing image, and our daemon connects it to the Car Thing's
microphones, buttons, wheel, screen, and USB port.

The stock Spotify app is gone, and Spotify published no Car Thing SDK. The
"SDKs" that exist in the community are flashing and hardware toolkits plus
firmware projects. They are listed below, with what we used from each.

## Existing Car Thing SDKs, tools, and code

| Project | License | What it is | Used by Muse Thing |
| --- | --- | --- | --- |
| [yocto-superbird](https://github.com/JoeyEamigh/yocto-superbird) | no license file listed | Yocto BSP: mainline Linux, u-boot, panel, BT, touch, rotary, PDM mic, kiosk templates, OTA | **Used directly** at pinned commit `6c72b0a` |
| [flashthing](https://github.com/JoeyEamigh/flashthing) | MIT | Rust flashing library, `flashthing-cli`, Node and WebUSB bindings | **Used for flashing** (documented in the Justfile) |
| [superbird-tool](https://github.com/ThingLabsOSS/superbird-tool) | no license file listed | Python toolkit for mask-ROM and U-Boot work with `pyamlboot` | Reference only |
| [superbird-uboot](https://github.com/ThingLabsOSS/superbird-uboot) | NOASSERTION | Mainline u-boot port for the Car Thing | Reference only |
| [superbird-fip-tools](https://github.com/ThingLabsOSS/superbird-fip-tools) | NOASSERTION | Go tools to sign, RAM-boot, and flash boot images | Reference only |
| [superbird-webapp](https://github.com/ThingLabsOSS/superbird-webapp) | no license file listed | Reconstructed source of the stock Car Thing web app | Reference only |
| [peek-carthing](https://github.com/ThingLabsOSS/peek-carthing) | no license file listed | Hardware inventory kernel module and tools | Reference only |
| [bridgething](https://github.com/JoeyEamigh/bridgething) | MIT | Rust daemon, kiosk runtime, phone gateway, web apps, BSP examples | Reference only (input/audio patterns) |
| [prelude](https://github.com/usenocturne/prelude) | GPL-3.0 | CarPlay and Android Auto; directs OTG host mode, USB DAC selection, Yocto image | Reference only; not copied |
| [BirdThing](https://github.com/nagarajan1295/BirdThing) | no license file listed | Python Car Thing daemon: PDM mic capture, knob/buttons, kiosk, BirdNET bridge | Reference only |
| [thing-revived](https://github.com/andremmfaria/thing-revived) | MIT | Yocto Chromium kiosk, terminal, settings, USB host networking and Wi-Fi notes | Reference only; not copied |
| [superbird-debian-kiosk](https://github.com/bishopdynamics/superbird-debian-kiosk) | MIT | Debian 11 image with Chromium kiosk and input scripts | Reference only |
| [nixos-superbird](https://github.com/JoeyEamigh/nixos-superbird) | MIT | NixOS images for the Car Thing; its author now recommends yocto-superbird | Reference only |
| [Nocturne](https://github.com/usenocturne/nocturne) | no license file listed | Custom firmware with companion app, wake word, voice features | Reference only |
| [Mira](https://github.com/mira-thing/mira-releases) | Apache-2.0 | Standalone firmware with on-device voice; builder, UI, daemon, voice stack in sibling repos (`mira-daemon` is GPL-3.0) | Reference only |
| [WispOS](https://github.com/picovrfbt/WispOS) | Apache-2.0 | Firmware and companion app with on-device voice | Reference only |
| [LlizardOS](https://github.com/pautown/llizardOS) | Apache-2.0 | Native raylib DRM UI, Mercury BLE daemon, plugins | Reference only |
| [NightOwl](https://github.com/caprado/nightowl) | no license file listed | Rust and Slint dashboard on DRM/KMS, USB Wi-Fi notes | Reference only |
| [carthing-mat](https://github.com/Infinitte/carthing-mat) | Apache-2.0 | Music Assistant remote over Bluetooth | Reference only |
| [carthing-apps](https://github.com/Gilzone/carthing-apps) | NOASSERTION | Offline web apps and a voice recorder for the Car Thing | Reference only |
| [DeskThing](https://github.com/ItsRiprod/DeskThing) / [GlanceThing](https://github.com/BluDood/GlanceThing) | MIT | Desktop companion apps with Car Thing apps and actions | Reference only |
| [Muse Gadget SDK](https://github.com/facebookincubator/muse-gadget-sdk) | Apache-2.0 | Official Muse device SDK; the Linux client is Python | **Imported and built** at pinned commit `bbded79` |
| [muse-gadget-headless](https://github.com/alston808/muse-gadget-headless) | MIT | Community guide and script to pair a Muse gadget on one Linux host and move the state | Reference for the pairing fallback |

Indexes and forums: [Spotify-Car-Thing-Links](https://github.com/Fexiven/Spotify-Car-Thing-Links),
[Thing Labs wiki](https://carthing.wiki/), [Thing Labs on GitHub](https://github.com/ThingLabsOSS),
[Thingify](https://thingify.tools/) image hosting, and
[flashthing](https://github.com/JoeyEamigh/flashthing).

More flashing tools and low-level references, none of them part of the Muse
build: [ThingFlash](https://github.com/BluDood/ThingFlash) (MIT, desktop
flasher), [libsuperbird](https://github.com/addidotlol/libsuperbird) (AGPL-3.0,
WebUSB flasher), the Terbium web flasher, Nocturne Connector
([nocturne-connector](https://github.com/usenocturne/nocturne-connector),
Apache-2.0; Wi-Fi bridge), [superbird-buildroot](https://github.com/frederic/superbird-buildroot)
(Buildroot for the stock 4.9 kernel), [superbird-bulkcmd](https://github.com/frederic/superbird-bulkcmd)
(U-Boot shell over USB), [notes-superbird](https://github.com/alexcaoys/notes-superbird)
(mainline U-Boot and Linux notes), and
[spotify-car-thing-reverse-engineering](https://github.com/err4o4/spotify-car-thing-reverse-engineering)
(notes, unbricking, ESP32 Wi-Fi dongle).

License values are what the GitHub API reported for each repository on the
survey date; "no license file listed" does not mean public domain. Muse Thing
copies code from none of the GPL or unlicensed projects. It uses the BSP layers,
the Apache-2.0 Muse SDK as a build input, and writes its own daemon, UI, and
glue.

### What we took from each kind of project

- **yocto-superbird**: the image and OTA machinery, kernel, DTS, Bluetooth
  bring-up, ALSA state, root filesystem layout, and kiosk drop-in pattern. We
  pin it and add a layer on top; we do not fork it.
- **bridgething / BirdThing / BSP examples**: the hardware facts. The input
  codes (`KEY_1` to `KEY_4`, `KEY_ESC`, `KEY_ENTER`, `KEY_M`, `REL_HWHEEL`),
  the 4-channel PDM capture path, the lack of a speaker, and the USB OTG
  single-port limit.
- **prelude / thing-revived**: the USB host-mode pattern: a powered OTG hub,
  a USB DAC, and USB Ethernet or Wi-Fi for network. Our image enables USB Audio
  and USB host network drivers, and ships a DHCP network file for USB Ethernet.
- **flashthing**: the first-install and flashing path.
- **Muse Gadget SDK**: the only official software development kit that applies.
  We package its Linux Python client, pair with BlueZ, and call its
  `LinkSession` and `VoiceCall` API in the real backend.

## Hardware and OS fit with the Muse SDK

Facts: Amlogic S905D2 (four Cortex-A53 cores, aarch64), 512 MB RAM, 4 GB eMMC,
800×480 touch screen, four PDM microphones, seven buttons plus a rotary wheel,
one USB-C OTG port shared with power, Bluetooth (BSP names BCM20703A2; an
independent teardown reports Infineon CYW20706, so the exact part is
unresolved), and no Wi-Fi and no speaker.

| Need | Muse Linux SDK or upstream Linux | Car Thing with `yocto-superbird` | Status |
| --- | --- | --- | --- |
| CPU and RAM | Linux with Python 3.9+; ARMv7 and aarch64 tested by the SDK community | Quad Cortex-A53 aarch64, 512 MB RAM | Meets; never run on this board |
| Kernel | Mainline Linux, BlueZ stack | Mainline Linux 7.0.2 with BSP patch stack, u-boot 2026.07 | In the image |
| Python | 3.9 or later | 3.14.4 in the pinned wrynose oe-core | Host-tested on 3.14.11 |
| Build tools | `setuptools>=77` | `python3-setuptools-native` 82.0.1 in oe-core | Wheel built with 82.0.1 |
| Crypto | `cryptography>=3.3.2` | `python3-cryptography` 46.0.5 in oe-core (maturin/Rust build) | Host-tested |
| WebSocket | `websockets>=15` | `python3-websockets` 16.0 in oe-core | Host-tested |
| BLE pairing | BlueZ, D-Bus, LE peripheral and GATT server | BCM/CYW radio, kernel `CONFIG_BT_LE=y`, `CONFIG_BT_HCIUART_BCM=y`, BlueZ 5.86 with BSP GATT LE-only patch, `python3-dbus` 1.4.0, `python3-pygobject` 3.56.1 | **Not verified on hardware** |
| Network to Muse | HTTPS and WebSocket on port 443 | Device mode: USB CDC-NCM to a host with internet sharing. Host mode: USB Ethernet on a powered OTG hub | Not verified on hardware |
| Microphone input | `VoiceCall` accepts any async source of 40 ms, 24 kHz mono PCM16 frames | PDM array via `arecord` on `hw:0,0` (S32_LE, 4 channels, 16 kHz), downmix, gain, resample | Not verified on hardware |
| Speaker output | `VoiceCall` writes PCM to an output object with `queue_bytes`, `queued_bytes`, `write`, `flush` | No speaker. Muse replies show as live Avatar text captions; `aplay` to a USB DAC in host mode is optional. No Bluetooth audio yet | Captions host-tested in the UI; hardware and audio unverified |
| Controls and screen | Not part of the SDK | evdev grab of buttons and wheel; Chromium kiosk on the 800×480 screen | Not verified on hardware |
| Persistent state | `identity.json`, `pairing.json`, `sdk_token` in the state directory | Read-only root with `/var` on the `data` partition; `/var/lib/musegadget` persists | Designed, not tested on image |
| SDK token | `mgst_...` from gadgets.muse.ai | `musething-setup --sdk-token` writes it with mode 0600 | Unit-tested |
| Pairing with the Muse app | Muse app plus an SDK token; BLE community pairing | Same | Pairing UI driven by SDK calls; not run on hardware |

### Why the SDK is a reasonable fit

- The SDK is pure Python on the device (cryptography and websockets are the
  only runtime dependencies), so aarch64 needs no SDK port.
- The BSP already handles the hard Car Thing hardware: the panel, touch, PDM
  microphones, rotary encoder, buttons, Bluetooth power and baud setup, USB
  role switch, and OTA.
- The SDK explicitly treats Bluetooth as pairing-only. Once paired, traffic is a
  Noise session to `wss://<noise_host>/v1/noise` over normal TCP 443. A paired
  state can be created on another Linux host and moved to the Car Thing.
- The image uses the same Python and library versions for which the pinned
  wrynose layers already have recipes.

### Known mismatches and limits

- **No upstream support.** Car Thing is not in the SDK board list or tests. We
  own every bug found on the board.
- **BLE peripheral mode is unproven on this radio and BlueZ build.** This is
  the largest risk. Use the [pairing fallback](#pairing-fallback) if the Muse
  app cannot discover the Car Thing.
- **No Wi-Fi and no speaker.** Muse cloud access and voice playback both
  depend on what is connected to the single USB-C port. Device mode gives
  network but no DAC; host mode gives a USB DAC (and USB Ethernet) but drops
  the gadget network and USB SSH. Captions work in device mode. Audio over
  Bluetooth (A2DP) is a later step; BlueZ in this image is set up for LE
  pairing, not A2DP.
- **512 MB RAM and a 516 MiB rootfs slot.** The prod image already carries
  Weston, Chromium, Mesa, and now Python, D-Bus, PyGObject, cryptography, and
  the SDK. Image size must be checked on the first real build.
- **No wake word.** The SDK's wake-word library is not built in this image;
  calls start and end from the dial, Back, or the UI.

### Next step: audio over Bluetooth

Call audio does not go to Bluetooth yet. Text captions are the default output on
the Avatar. To add audio later, the image needs an A2DP sink and a way to route
`VoiceCall` PCM to it (for example PipeWire or BlueALSA with BlueZ audio
profiles). The image's BlueZ setup targets LE pairing, so prove BLE pairing on
the Car Thing radio first, then check which Bluetooth roles the board supports.

## How the SDK is imported and built

`meta-muse-thing/recipes-extended/musegadget/musegadget_0.1.0.bb` fetches the
SDK from `https://github.com/facebookincubator/muse-gadget-sdk.git` at commit
`bbded79c94d50ed3dfe5b0e4bce882c88d849507` (Apache-2.0). The Python project is in
the `linux/` subdirectory, so the recipe sets `PEP517_SOURCE_PATH` to
`${S}/linux` and inherits `python_setuptools_build_meta`. The pinned wrynose
layers supply the whole dependency chain from openembedded-core, so this layer
adds no Python recipes:

| Need | Package | Version at the pins | Source |
| --- | --- | --- | --- |
| Interpreter | `python3` | 3.14.4 | oe-core `python3_3.14.4.bb` |
| Build backend | `python3-setuptools-native` | 82.0.1 | oe-core `python3-setuptools_82.0.1.bb` |
| Crypto | `python3-cryptography` (pulls `python3-cffi`) | 46.0.5 (cffi 2.0.0) | oe-core; builds with maturin 1.12.4 and Rust 1.94.1 |
| WebSocket | `python3-websockets` | 16.0 | oe-core `python3-websockets_16.0.bb` |
| D-Bus (pairing) | `python3-dbus` | 1.4.0 | oe-core |
| GLib (pairing) | `python3-pygobject` | 3.56.1 | oe-core |
| Bluetooth | `bluez5` | 5.86 | oe-core plus BSP bbappend |
| Certificates | `ca-certificates` | oe-core version | oe-core |
| Audio tools | `alsa-utils-aplay` (ships `aplay` and `arecord`) | 1.2.15.2 | oe-core |

`meta-muse-thing/conf/layer.conf` lists only `wrynose` as compatible because
those Python recipes live in oe-core at that release. The BSP's kas manifest
already enables the oe-core, meta-openembedded, meta-meson, meta-swupdate, and
Chromium layers.

The recipe installs the wheel into Python's site-packages, including
`musegadget/data/*` (device guide and service files), and adds runtime
dependencies for the modules our daemon imports: config and identity, pairing
over BlueZ/D-Bus, link client, and voice call. We do not install the SDK's own
systemd service, because `musethingd` owns the call and pairing lifecycle.

### Host verification done on 2026-12-31

These checks used the pinned SDK and the same library versions as the image,
on the workspace's x86-64 host. They prove the Python side; they do not replace
a Yocto build.

- Built the SDK wheel with Python 3.14.11, setuptools 82.0.1, and no build
  isolation (the same mode as Yocto's `python_setuptools_build_meta`):
  `musegadget-0.1.0-py3-none-any.whl`, 58 files, with `data/*` and entry point.
- Installed and imported the SDK with Python 3.14.11, cryptography 46.0.5, and
  websockets 16.0.
- Ran 609 upstream SDK tests on Python 3.14.11 with those versions
  (`test_config`, `test_identity`, `test_server_hosts`, `test_muse_api`,
  `test_link_client`, `test_redirect_origin`, `test_ble_setup`, `test_pair`):
  all passed.
- Our `tests/test_sdk_contract.py` checks the real SDK event classes, the
  `DeviceDescription` / `LinkSession` / `VoiceCall` arguments used by
  `RealMuseBackend`, the playback output protocol, state reading, pairing
  preflight, fetch error mapping, transport rejection mapping, and pairing
  token checks. `scripts/sdk-check.sh` (or `just sdk-check`) repeats this.
- Checked the pinned oe-core recipe versions and package names listed in the
  table above by reading the files in the repositories at the exact BSP
  commits.

### Not verified

- No bitbake or kas build was run (this workspace has no Docker, kas, or
  bitbake). Recipe syntax, file references, and package names were checked by
  reading them against the pinned layers.
- No Car Thing hardware was available. Boot, panel, touch, evdev grab, PDM
  microphones, USB role switch, USB DAC playback, BLE advertising and pairing,
  network, OTA, and state persistence across reboot are all untested on device.
- No real Muse cloud call was made. We have no SDK token, Muse account, or
  pairing.

## First-build checklist

1. **Image size.** The prod rootfs slot is 516 MiB (`SUPERBIRD_ROOT_PART_SIZE`).
   Watch `superbird-headroom-check` and the size report. If it overflows,
   remove dev-only packages, switch packages to `--gc-sections`/stripped where
   possible, or raise the partition size only with a matching flash layout.
2. **Cryptography build.** `python3-cryptography` 46.0.5 compiles Rust crates
   and links OpenSSL. The pinned layers include Rust 1.94.1 and maturin 1.12.4,
   and the BSP already builds Chromium, but this is the heaviest new native
   dependency. Check `bitbake python3-cryptography` first if the full build
   fails.
3. **Kernel fragment.** The BSP kernel recipe merges every extra `*.cfg` file in
   `UNPACKDIR`, so `musething-usb-host.cfg` is applied after
   `superbird-disable.cfg`. Confirm `CONFIG_SND_USB_AUDIO=y` and
   `CONFIG_USB_DWC2_DUAL_ROLE=y` in the built `.config`.
4. **Python/websockets/cryptography runtime.** Run
   `python3 -c 'import musegadget, cryptography, websockets, dbus, gi'` on the
   device. Check `python3 -c 'import websockets; print(websockets.__version__)'`
   reports 16.0.
5. **State and service.** Check `systemctl status musethingd`, `journalctl -u
   musethingd`, `ls -la /var/lib/musegadget` (mode 0700 dir, 0600 files), and
   `curl -s http://127.0.0.1:8787/api/state`.
6. **Bluetooth.** `systemctl status bluetooth superbird-bluetooth`,
   `bluetoothctl show` (expect a controller and a peripheral role), then open
   Settings → Muse pairing.

## Hardware checks to run once

1. `bluetoothctl show` lists the controller and `Roles: peripheral`.
2. `musething-setup --sdk-token ...` then Pair in Settings; the Muse app sees
   `MuseGadgetXXXXXX`; pairing finishes; Home shows Paired.
3. After a reboot, pairing and settings persist (`/var` is the data partition).
4. Press the dial: call starts, the orb moves to listening, and the daemon logs
   a Noise session and a `VoiceCall` start.
5. Speak a test question. Confirm the reply streams as a live caption under the
   Avatar on Face and Home (with the Live tag) and that the transcript appears
   in Chat (device mode is enough).
6. Optional USB audio today: in host mode with a powered OTG hub, USB Ethernet,
   and a USB DAC, speak again and confirm audio comes out of the DAC. Test
   unplugging the DAC during a reply: the call should continue with captions
   and a warning. Bluetooth audio is not part of this build.
7. Press all four presets, the wheel, Back, the dial, and M. Each should act on
   the UI or the microphone. Mute should zero the microphone level.
8. Test a 30-second silence to confirm the idle timeout, and a second call to
   confirm re-use of the session code.

## Pairing fallback

If the Car Thing cannot advertise as a BLE peripheral, pair on a normal Linux
computer with Bluetooth LE and move the SDK state. This is the method documented
by [muse-gadget-headless](https://github.com/alston808/muse-gadget-headless) and
supported by the SDK's design: Bluetooth is used only for the first handshake.
The three files are the whole state: `identity.json`, `pairing.json`, and
`sdk_token`. They must stay root-only (0600) in a 0700 directory.

1. On the Car Thing, store the token with `musething-setup --sdk-token ...` and
   let the daemon start once so `/var/lib/musegadget/identity.json` exists.
   Check the BLE name in Settings (or `musething-setup --show`).
2. On a BLE-capable Linux host with the Muse SDK installed, put that
   `identity.json` and `sdk_token` in the SDK state directory (default
   `/var/lib/musegadget`). Run the SDK's pairing window there, for example
   `sudo musegadget pair`, and finish pairing in the Muse app. The app must
   list the same `MuseGadgetXXXXXX` name as the Car Thing.
3. Stop the SDK service on the pairing host (`systemctl disable --now
   musegadget`) so only one host uses the identity. Copy `pairing.json` back to
   `/var/lib/musegadget/` on the Car Thing, keep the existing `identity.json`,
   set mode 0600, and restart `musethingd`.
4. Confirm Home shows Paired and a call reaches Muse. Never run two gizmos with
   the same identity at the same time.

The Muse SDK's community pairing has no manufacturer verification and cannot
prevent an active man-in-the-middle on the pairing link. Pair on a network you
trust. The helper script in `muse-gadget-headless` automates the copy with
checks for the token format and a matching identity; read it before running it.

## Sources

- Muse Gadget SDK: <https://github.com/facebookincubator/muse-gadget-sdk>
  (Linux README, `linux/pyproject.toml`, `linux/src/musegadget/pair.py`,
  `voice_call.py`, `link_client.py`, `muse_api.py`, `config.py`, `identity.py`,
  `linux/install.sh` at commit `bbded79`).
- Muse Gadget SDK headless state move:
  <https://github.com/alston808/muse-gadget-headless>.
- yocto-superbird: <https://github.com/JoeyEamigh/yocto-superbird> (README,
  `kas/base.yml`, `meta-superbird/conf`, kernel recipe and configs, DTS,
  Bluetooth unit, `superbird-audio`, `superbird-usb-role`, BSP README).
- Pinned openembedded-core and meta-openembedded trees at the commits in
  `kas/base.yml` (`42fa856a`, `42022286`): Python, cryptography, websockets,
  dbus, pygobject, cffi, BlueZ, alsa-utils recipes.
- Car Thing hardware: EDN teardown
  <https://www.edn.com/spotifys-car-thing-why-does-it-exist-is-the-crux-of-the-questioning>,
  NoFakeTech specification page <https://nofaketech.com/products/spotify-car-thing>,
  and the hardware notes in `thing-revived/docs/research/research.md`.
- Project list: the repositories linked in the table, the
  [Spotify-Car-Thing-Links](https://github.com/Fexiven/Spotify-Car-Thing-Links)
  collection (reviewed December 2026), and GitHub search for `superbird`,
  `car thing`, and `carthing` repositories.
