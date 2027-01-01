# Muse Thing follow-up task tracker

Updated 2027-01-01. This turns the ranked follow-up list into tasks with
acceptance criteria and prep artifacts. Check a box only when its acceptance
criteria pass. Hardware tasks stay open until a real Car Thing run is recorded
in [hardware-validation-runbook.md](hardware-validation-runbook.md).

This batch prepared T1/T2 with a build preflight, device runbook, and doctor;
T3 with a Diagnostics overlay and doctor; and T4 with backend, API, and UI
support. T5-T10 have concrete plans and file targets below. The host suite
currently passes 150 tests (9 SDK contract tests skipped).

## Status at a glance

| ID | Task | Priority | Status |
| --- | --- | --- | --- |
| T1 | Hardware build, flash, and bring-up validation | 1 | Prep ready; hardware run open (runbook, build-preflight, release workflow) |
| T2 | Audio and Bluetooth hardware validation | 2 | Prep ready; hardware run open (runbook, doctor) |
| T3 | Diagnostics screen and device doctor | 3 | Prep batch complete: doctor command, overlay, and build identity; device run open |
| T4 | Bluetooth extras | 4 | Prep batch complete: backend, API, and UI; device validation open |
| T5 | Volume gaps | 5 | Planned: plan only |
| T6 | Physical hold gestures validation and completion | 6 | Planned: validation steps in runbook; host code exists |
| T7 | Sound panel and quiet cues | 7 | Planned: plan only |
| T8 | Network & USB detail and role-switch confirmation | 8 | Planned: plan only |
| T9 | Display, Ambient, Power, and OTA screens | 9 | Planned: plan only |
| T10 | Touch gestures and accessibility | 10 | Planned: plan only |

## Tasks

### T1. Hardware build, flash, and bring-up validation

- **Value:** Highest. Nothing in device mode is proven until the image boots on
  Car Thing.
- **Acceptance:** a clean image build completes with sufficient rootfs headroom;
  the dev image boots, shows Weston/Chromium, accepts input, and answers on
  `http://127.0.0.1:8787/api/health`; the prod kiosk image boots to the
  faceplate; all results and logs are recorded in the runbook evidence table.
- **Dependencies:** build host with Docker or Podman and `kas-container`;
  Car Thing in maskrom; USB-C data cable; UART adapter recommended; reflash path.
- **Files/actions:** `kas/musething.yml`, `Justfile`, `scripts/build-preflight.sh`,
  `.github/workflows/dev-image-release.yml`, `.github/workflows/ci.yml`,
  `scripts/check-flashable-zip.mjs`, `scripts/setup-ci-runner.sh`,
  `docs/hardware-validation-runbook.md`, `docs/release-pipeline-spec.md`,
  `docs/carthing-ecosystem.md`, `meta-muse-thing/` recipes,
  `superbird-headroom-check`.
- **Prep artifacts:** runbook build/flash/boot sections,
  `scripts/build-preflight.sh`, and the release workflow (builds `dev`, `prod`,
  or `all`; validates FlashThing ZIPs and optional token staging; publishes
  ZIP/OTA files with checksums, manifests, attestation, build identity, and
  release notes; not yet run).
- **Not possible in this workspace:** bitbake build, release workflow run,
  attestation verification, flashing, and serial capture (no Docker/kas/bitbake,
  no hardware).

### T2. Audio and Bluetooth hardware validation

- **Value:** High. Captions work without a speaker, but sound and Bluetooth are
  the largest untested paths.
- **Acceptance:** `aplay -L` lists BlueALSA; a paired speaker plays reply audio
  and the test chime; disconnect during use falls back to captions and
  reconnects; BLE Muse pairing and A2DP coexist; a USB DAC in host mode plays
  audio and unplugging it falls back; evidence is recorded.
- **Dependencies:** T1; Bluetooth A2DP speaker; powered OTG hub, USB Ethernet,
  and USB DAC for host-mode checks; Muse account/token and phone app.
- **Files/actions:** `musething/audio.py`, `musething/bluetooth_audio.py`,
  `musething/daemon.py`, `meta-muse-thing/recipes-extended/musething/`,
  `meta-muse-thing/recipes-kernel/linux/files/musething-usb-host.cfg`,
  `bluealsa.service`, `aplay`/`arecord`.
- **Prep artifacts:** runbook audio, Bluetooth, and USB sections;
  `musething-doctor` checks for kernel options, ALSA, BlueALSA, and services.
- **Not possible here:** real BlueZ/BlueALSA D-Bus calls, `aplay` playback, and
  A2DP/BLE radio coexistence.

### T3. Diagnostics screen and device doctor

- **Value:** High for hardware bring-up. It makes failures visible without
  guessing commands over SSH.
- **Acceptance:** `musething-doctor` prints pass/warn/fail checks with clear
  next steps and exits nonzero on a failed check; the Settings Diagnostics
  view shows inputs, audio, Bluetooth, network, SDK, and system facts from the
  daemon state and works at 800x480 with wheel/Dial focus.
- **Dependencies:** none for host/device code; device values depend on T1.
- **Files/actions:** `musething/doctor.py`, `tests/test_doctor.py`,
  `meta-muse-thing/recipes-extended/musething/files/musething-doctor`,
  `meta-muse-thing/recipes-extended/musething/musething_0.1.0.bb`,
  `musething/daemon.py` (snapshot), `web/index.html`, `web/app.js`,
  `web/style.css`, `tests/test_server.py`.
- **Prep artifacts added this batch:** doctor module, tests, installed wrapper,
  and Diagnostics overlay. Run the doctor on the device during T1/T2 and record
  the result.

### T4. Bluetooth extras

- **Value:** Medium-high. Removes daily friction after disconnect works.
- **Acceptance:**
  - the last connected speaker reconnects on boot when output is `auto` or that
    speaker; failure does not block startup or override an explicit USB/none
    choice;
  - Forget asks for confirmation, removes/untrusts the device, refreshes the
    list, and clears a saved matching output to `auto`;
  - a speaker alias saves, survives restart, and appears in lists/output labels;
  - Scan shows Scan/Stop while running and a stopped scan reports clearly;
  - paired non-audio devices produce a short “phone audio, not a speaker” hint.
- **Dependencies:** T2 for real BlueZ confirmation; fake backend covers logic.
- **Files/actions:** `musething/bluetooth_audio.py`,
  `musething/settings.py`, `musething/daemon.py`, `musething/server.py`,
  `web/index.html`, `web/app.js`, `web/style.css`, `tests/test_bluetooth_audio.py`,
  `tests/test_daemon.py`, `tests/test_server.py`, `tests/test_settings_input.py`.
- **Prep artifacts added this batch:** backend stop-scan/forget/other-paired
  tracking, settings aliases/last speaker, daemon actions, API actions,
  Bluetooth card controls, and tests. Rename text entry still needs an input
  method (no on-screen keyboard yet).

### T5. Volume gaps

- **Value:** Medium. Improves sound control once real levels are known.
- **Acceptance:** volume saves per individual speaker as well as per class;
  wheel changes a focused volume control directly without losing focus;
  calibrated 0–100% levels are documented for `aplay` and BlueALSA.
- **Dependencies:** T2 for calibration; T4 settings schema for per-speaker keys.
- **Files/actions:** `musething/settings.py` (volume map migration),
  `musething/daemon.py`, `web/app.js` (wheel when focus is on a volume value),
  `tests/test_settings_input.py`, `tests/test_daemon.py`.
- **Prep artifacts:** runbook volume/chime check steps only. No code changes
  this batch.

### T6. Physical hold gestures validation and completion

- **Value:** Medium. Host code handles key down/up and 750 ms holds, but feel
  and repeat behavior are unverified.
- **Acceptance:** on hardware, short/hold for Dial, Back, Mute, and presets
  match the Control Legend; no stuck-key or double-fire; hold threshold is
  comfortable; tune `LONG_PRESS_S` if needed and update Control Legend/setup.
- **Dependencies:** T1 (and T2 for mute during a call).
- **Files/actions:** `musething/input.py`, `musething/daemon.py`
  (`LONG_PRESS_S`), `web/index.html` Control Legend, `tests/test_daemon.py`.
- **Prep artifacts:** runbook input test section with `evtest` and expected
  codes. No code changes this batch.

### T7. Sound panel and quiet cues

- **Value:** Medium. Adds tactile feedback without making captions secondary.
- **Acceptance:** Mute long-hold outside a call opens a Sound panel; cues are
  optional, quiet, and never block captions or calls; setting persists and can
  be disabled.
- **Dependencies:** T2 (real audio output); T6 (Mute hold behavior).
- **Files/actions:** `musething/daemon.py` (`OVERLAY_DEFAULTS`, input hold),
  `musething/settings.py` (`cues` choice), `musething/audio.py` (short cue
  generator), `web/index.html`, `web/app.js`, `web/style.css`.
- **Prep artifacts:** plan only. Reuse `generate_test_tone` style for short
  non-blocking cues and keep audio output shared with the speaker test.

### T8. Network & USB detail and role-switch confirmation

- **Value:** Medium. Explains the single-port tradeoff and prevents accidental
  SSH lockout.
- **Acceptance:** a Network & USB panel shows interface, IP, USB role, and
  attached DAC; changing role requires explicit confirmation and explains that
  USB gadget SSH stops; host/device switch remains recoverable via UART.
- **Dependencies:** T1/T2 for BSP helper `superbird-usb-role` validation.
- **Files/actions:** `musething/daemon.py` (role/attachment state),
  `web/index.html` (detail overlay/confirm), `web/app.js`, `web/style.css`,
  `musething/system_info.py` (network facts).
- **Prep artifacts:** plan only; runbook has the safe manual role-switch and
  recovery commands.

### T9. Display, Ambient, Power, and OTA screens

- **Value:** Medium to high, but needs hardware paths to be truthful.
- **Acceptance:** brightness/night mode uses a real backlight path or clearly
  software fallback; ambient timeout works; reset, restart, power off, and OTA
  show honest state or “not configured”; destructive actions confirm.
- **Dependencies:** T1; board backlight/PMIC/SWUpdate validation.
- **Files/actions:** `web/index.html`, `web/app.js`, `web/style.css`,
  `musething/daemon.py`, `musething/server.py`, `meta-muse-thing/` OTA recipes
  and service permissions, Linux backlight/PMIC helpers.
- **Prep artifacts:** plan only; runbook includes first OTA and rollback checks.

### T10. Touch gestures and accessibility

- **Value:** Medium. Improves touch parity and readability after panel checks.
- **Acceptance:** swipe left/right switches tabs, top-edge swipe opens Quick
  Settings, bottom swipe closes dismissible sheets; contrast and touch target
  checks pass; focus stays visible and reachable by wheel/Dial.
- **Dependencies:** T1 for touch panel validation; T4/T3 screens for coverage.
- **Files/actions:** `web/app.js` (pointer/touch gesture handlers),
  `web/style.css` (touch-action, contrast, target sizes), `web/index.html`
  (aria labels), tests with Playwright or simulator checks.
- **Prep artifacts:** plan only. Use pointer events and ignore controlled
  scroll areas so gestures do not fight lists.

## Next execution order

1. T1: build with `scripts/build-preflight.sh --checks`, flash the dev image,
   run `musething-doctor`, record evidence.
2. T2: validate Bluetooth audio, BLE Muse coexistence, and USB DAC; fix any
   real-driver failures before UI polish.
3. T3: run the Diagnostics overlay and doctor on device; fix gaps found.
4. T4: verify auto-reconnect, forget, scan stop, alias display, and phone-audio
   hint on hardware; decide how rename text entry should work.
5. T6: validate hold gestures while the device is on the bench.
6. T5, T7, T8, T9, T10: implement in that order, keeping captions and recovery
   paths intact.

## What cannot be done here

- No Car Thing hardware: no boot, panel/touch, evdev, PDM microphone, USB role
  switch, USB DAC, Bluetooth radio, or Muse cloud testing.
- No Docker, `kas-container`, or bitbake: the Yocto image and recipes are not
  compiled in this workspace.
- No real D-Bus, BlueZ, BlueALSA, or `aplay` playback here; those paths are
  covered by fake backends and code review only.
