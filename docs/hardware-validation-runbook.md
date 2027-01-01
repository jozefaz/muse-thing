# Muse Thing hardware validation runbook

Use this on a real Car Thing with a build host. Run steps in order and record
each result in the evidence table. Keep serial/UART access ready before you
flash anything. Commands run in the repo root unless noted.

Known unknowns on first hardware run: Yocto recipe resolution and rootfs
headroom, panel/touch/evdev behavior, PDM mic capture, real BlueZ D-Bus backend,
BlueALSA A2DP playback, BLE Muse pairing sharing the radio with A2DP, USB role
switch, USB DAC audio, `aplay` chime tail, Muse cloud calls, and OTA.

## 1. Build host prep

Prerequisites: Linux host with Docker or Podman, `kas-container`, `git`,
`python3`, and `flashthing-cli` for flashing. `node` is optional for the JS
syntax check.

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

## 2. Flash and get access

Flash the **dev image first** (Weston desktop, VNC, `evtest`, `amixer`, extra
shell tools). Use prod only after dev checks pass.

```sh
superbird-reboot-to-maskrom
# or: hold presets 1+4 while plugging USB
flashthing-cli build/tmp/deploy/images/superbird/musething-dev-image-superbird-flashthing.zip
```

After the device reboots in device mode, connect over USB-C gadget networking:

```sh
ssh root@musething.local
# The image sets an empty root password; set one if the device is reachable
# by others: passwd
```

Host mode removes USB gadget SSH. Keep a UART adapter connected or a USB
Ethernet adapter on a powered hub ready before switching roles. If the network
name does not resolve, find the address on the host USB interface or use UART.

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
  plugging USB) and reflash the last good flashthing zip.
- Keep stock firmware and the last good dev/prod zip available before testing.

## Evidence table

Fill this in for the actual run. Save logs under `docs/evidence/<date>/` or
attach paths in the PR/notes.

| Check | Command / action | Expected | Result | Log path |
| --- | --- | --- | --- | --- |
| Build preflight | `scripts/build-preflight.sh --checks` | exit 0 | | |
| Image build | `just build` | all targets built | | |
| Rootfs headroom | build size report | fits 516 MiB slot | | |
| Kernel config | grep built `.config` | both options `=y` | | |
| Flash dev image | `flashthing-cli …dev…zip` | boots | | |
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
