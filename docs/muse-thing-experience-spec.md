# Muse Thing — Complete End-to-End Experience Specification

**Status:** Target experience spec (Round 1). This document describes the complete
user experience Muse Thing should deliver. It separates what is **implemented now**
from what is **specified here** and what **needs hardware or SDK validation**.

**Date:** 2026-12-31

**Related docs:** [README](../README.md),
[Car Thing ecosystem and hardware fit](carthing-ecosystem.md),
[Round 2 charm and gadget brainstorm](muse-thing-charm-brainstorm.md).

**Status labels used in this document**

| Label | Meaning |
| --- | --- |
| **Now** | Built and host-tested in this repository. Not yet verified on Car Thing hardware. |
| **Spec** | Required behavior for the complete experience. Not built yet unless marked Now. |
| **Validate** | Needs a real Car Thing, the built Yocto image, a real Muse account, or real Bluetooth/USB hardware before it can be trusted. |
| **Future** | Belongs to Round 2 or later. Listed in the companion brainstorm document. |

**Phase 0 progress (2027-01-01):** The input reader now sends key down/up.
The daemon tracks hold time, fires 750 ms long-press actions, and keeps focus
state for Settings and dialogs. Quick Actions, Quick Settings, Output picker,
Control Legend, and Ambient overlays work with wheel focus and Dial select.
The Control Legend now has Buttons, Wheel & touch, and Status & icons tabs and
opens from the rail footer, Face hints, Controls card, Preset 2 long press, and
Help card. The setup wizard auto-opens on first boot, saves progress and skipped
steps, resumes after a restart, and can be replayed or skipped from Settings →
Setup & help. Network, token, pairing, and speaker steps read existing daemon
state and show simulator copy where no hardware exists. The Output picker now
lists Auto, Captions only, full USB/ALSA names with `plughw` ids, and Bluetooth
speakers with state and MAC tail; it includes Scan, Refresh devices, and Test
these speakers. Volume saves separately for Bluetooth and USB outputs in 10%
steps. Test speaker plays a generated 1-second chime (or reports captions only),
and Bluetooth Disconnect drives offline/captions-fallback states while Auto
skips the offline speaker. Bluetooth extras now include Stop scan, Forget with
confirmation, saved aliases shown in lists, last-speaker auto-reconnect on boot
when output is Auto or that speaker, and a paired phone-audio hint. Settings →
Hardware & system opens Diagnostics with daemon, microphone, speaker,
Bluetooth, network, Muse, input, and system facts; the installed
`musething-doctor` command checks runtime imports, tools, services, kernel
options, ALSA/BlueALSA, state permissions, and API health. The simulator sends
the same down/up events from the keyboard. These parts are host-tested and
simulator-checked with fake backends; real Car Thing key timing, real Bluetooth
pairing/disconnect/forget, `aplay` chime volume, and speaker selection in the
wizard are still **Validate**. Hardware build/flash/check steps are in
`docs/hardware-validation-runbook.md`; task status is in
`docs/muse-thing-followups.md`. The rest of Phase 0 remains **Spec**.

---

## Contents

1. Product promise, principles, and success criteria
2. Hardware and capability map
3. Navigation, focus, and the complete control grammar
4. Screen-by-screen specification
5. Overlays, wizards, and system screens
6. Icons, visual language, animation, and sound cues
7. End-to-end user workflows
8. Detailed functional requirements and gap list
9. Non-functional requirements
10. State, API, settings, and architecture plan
11. Testing, accessibility, and documentation plan
12. Phased delivery, risks, and traceability matrix

---

## 1. Product promise, principles, and success criteria

### 1.1 Product promise

Muse Thing turns a Spotify Car Thing into a complete, calm, voice-first Muse
gadget and desk charm. Every part of the hardware has a clear job:

- **Four microphones** hear the user clearly and show honest mute and level state.
- **Seven physical buttons and the wheel** give fast control without looking.
- **The wheel center button** is the main "select / talk" control, with a clear
  secondary function everywhere.
- **The 800×480 touch screen** shows captions, state, navigation, settings, and
  setup. Touch and physical controls have parity.
- **The speaker path** uses a Bluetooth A2DP speaker or USB DAC when present.
  Captions are always present and always the fallback.
- **The USB-C port** carries power, network in device mode, or USB host devices.
- **The Bluetooth radio** serves Muse pairing and Bluetooth audio, with clear
  status when the two roles need to share the radio.
- **The face, colors, icons, motion, and sound cues** make every state visible,
  even when the speaker is silent.

Nothing on the device should be decorative-only, hidden in a log, or unreachable
by touch or by physical control.

### 1.2 Experience principles

1. **Captions first, always.** Spoken audio is optional; the conversation stays
   usable with no speaker at all.
2. **Physical and touch parity.** Every physical action has a touch equivalent.
   Every touch action has a physical or focus-based equivalent where practical.
3. **No dead controls.** Each button, long press, wheel turn, touch target, icon,
   card, and animation maps to a function or clear status.
4. **One glance, one press.** Home shows call state, Muse link, microphone level,
   speaker output, network/system health, and the last reply without scrolling.
5. **State is never silent.** Every transition has a visible state: pill, icon,
   color, text, caption, toast, or modal. Errors explain what happened and the
   next action.
6. **Graceful degradation.** Bluetooth missing, speaker offline, no network, no
   Muse token, or missing SDK all produce a usable screen and a next step.
7. **Calm by default.** Motion is soft, sound cues are short and optional, and
   ambient mode reduces the screen to the face, caption, and clock.
8. **Private by default.** The API binds to loopback on device, secrets are never
   shown, transcripts stay local, and Bluetooth pairing warns about Just Works.
9. **Fast and small.** The UI must stay responsive within 512 MB RAM and the
   800×480 panel. No feature may block the event loop or the call pipeline.
10. **Documented end to end.** Every screen, control, state, and error has a
    matching line in the on-device help, the README, and this spec.

### 1.3 Success criteria for the complete experience

The experience is "complete" when all of these are true on a real Car Thing:

- A new user can go from first boot to a successful voice call using only the
  screen, the physical controls, and a one-time SSH/setup step for the Muse token.
- Every physical input is used and documented: Dial press, Dial hold, wheel turn,
  Presets 1–4 short and long, Back short and long, Mute short and long, and touch
  tap/swipe/long-press.
- Every existing screen element and existing UI action has a defined purpose and
  is reachable. No card, chip, pill, button, icon, or animation is orphaned.
- A call can be started, muted, ended, read, and reviewed without a speaker.
- A Bluetooth speaker can be discovered, paired, connected, switched, forgotten,
  and recovered from failure in the UI. Captions remain visible when audio fails.
- A USB DAC and USB host mode are documented with the same level of care, and
  switching back to device mode is clear.
- Network, power, USB role, Muse pairing, token state, and storage are visible in
  Settings and Diagnostics with actionable messages.
- The on-device Control Legend and Help screens explain every button combination
  and every icon in under two minutes.
- The simulator mirrors every screen, control, state, and error path for
  host-side testing and screenshots.

### 1.4 Non-goals for Round 1

- Wake word and always-listening voice detection (unless the SDK path is proven;
  listed as a Round 2 opportunity).
- Local music playback or Spotify replacement.
- Built-in Wi-Fi or a built-in speaker; hardware has neither.
- Multi-user accounts, cloud sync, or phone companion apps.
- General-purpose on-screen keyboard. Setup text that needs typing stays in the
  setup helper or future companion flow.

---

## 2. Hardware and capability map

| Hardware | Facts | Current use (Now) | Target use (Spec) | Constraints / Validate |
| --- | --- | --- | --- | --- |
| Display | 800×480 portrait panel rotated to landscape by Weston; touchscreen | Chromium kiosk faceplate; all screens and overlays | All screens, captions, focus ring, brightness/night mode, ambient clock, setup wizards, help | Backlight control path and brightness range need Validate on image |
| Touch | Single-touch or multi-touch capability not yet confirmed | Tap buttons, cycle controls, scan/connect, scroll panes | Tap, swipe between tabs, edge swipe for Quick Settings, long-press help, scroll with drag; pinch only if hardware supports and it adds value | Validate touch points and gesture reliability |
| Microphones | 4-channel PDM array via `arecord` on `hw:0,0`, 16 kHz S32_LE; downmix, gain, 16→24 kHz resample | Live capture during calls; gain (0/6/12/18 dB), noise gate (Open/Medium/High), mute, live meter | Same pipeline plus per-channel health check, input test, mute hold-to-talk, privacy notice, level calibration | Hardware capture, gain steps, and acoustic performance Validate |
| Speaker | **No internal speaker.** External output only | Bluetooth A2DP source via BlueALSA; USB DAC via `aplay`; captions fallback | Same plus volume control, output test tone, sound cues, quiet mode, speaker routing status, latency-safe fallback | Bluetooth + USB DAC Validate on hardware |
| Dial / center button | `KEY_ENTER` (keyboard Enter code); down/up events now sent | Select focused Settings/dialog control; otherwise toggle call; hold starts/ends a call globally | Primary Select/Talk button; activates focused control; long press starts/ends call from anywhere; confirms modals | Down/up and hold implemented and host-tested; Validate key repeat and timing on hardware |
| Wheel | `REL_HWHEEL` rotary events, clamped ±4 per event | Scrolls the active pane by delta × 64 px | Scroll content, move focus ring on Settings/overlays, change values (volume/brightness/output), adjust sliders, cycle choices | Validate detent feel, direction, acceleration, and focus behavior |
| Preset 1 | `KEY_1` | Home tab | Short: Home. Long: Quick Actions sheet | Validate long-press threshold and accidental triggers |
| Preset 2 | `KEY_2` | Chat tab | Short: Chat. Long: jump to latest reply / open transcript actions | Validate |
| Preset 3 | `KEY_3` | Face tab | Short: Face. Long: toggle Ambient/Desk mode | Validate screen dim path |
| Preset 4 | `KEY_4` | Settings tab | Short: Settings. Long: Quick Settings sheet | Validate |
| Back | `KEY_ESC` | End active call, otherwise Home | Short: close top overlay → go back one screen → end call confirmation/end; long: Home; swallow only when handled | Validate repeat and gesture edge cases |
| Mute | `KEY_M` | Toggle microphone mute | Short: latch/unlatch mic mute; hold during call: momentary mute while held; hold outside call: Sound/quiet panel | Validate key release for hold behavior |
| USB-C | Single OTG port shared by power, device gadget networking (`uncm*`), and host mode | Device mode CDC-NCM; host mode USB DAC/network; no UI role switch | Guided USB Role screen, mode status, DAC output, USB Ethernet status, recovery path, on-screen explanation of tradeoffs | Host/device role switch and reboot Validate |
| Bluetooth | BCM/CYW radio, BlueZ 5.86, BLE peripheral for Muse pairing, A2DP profiles for BlueALSA | BLE pairing window; Bluetooth speaker scan/pair/trust/connect; A2DP source playback | Full Bluetooth center: Muse link, speaker list, forget, reconnect, diagnostic state, coexistence warnings, pairing timeout guidance | BLE + A2DP coexistence, real D-Bus flow, audio quality Validate |
| Network | No Wi-Fi; device-mode USB CDC-NCM or host-mode USB Ethernet; outbound HTTPS/WSS | Network monitor chip/card; Muse cloud calls | Network detail screen, connection guide, latency/online test, DNS/route visibility, offline retry | Network probe and real Muse connection Validate |
| System sensors | Thermal zones, memory, load, uptime, CPU temp | System card and Settings hardware facts | Diagnostics tile, thermal warning, memory pressure notice, restart service/power options | Thermal thresholds Validate |
| Storage | 4 GB eMMC; `/var` persists; read-only rootfs | `/var/lib/musegadget` and `/var/lib/musething` state | Settings backup/export (text/logs), transcript retention controls, update slot awareness | Storage limits and partition behavior Validate |
| Power | USB-C powered; battery, ambient light sensor, LED, haptic motor, and speakers are **not confirmed/available** | None | Show power/charging status if available; never promise a battery or light sensor; no haptic dependency | Validate actual hardware features before designing around them |

---

## 3. Navigation, focus, and the complete control grammar

### 3.1 Screen map

**Anchor screens (always reachable from Presets 1–4 and the left rail):**

| # | Screen | Primary job | Default control focus |
| --- | --- | --- | --- |
| 1 | **Home** | Glanceable status and start/end conversation | Talk button |
| 2 | **Chat** | Read the live transcript and review past replies | Start/End button; wheel scrolls transcript |
| 3 | **Face** | Ambient face, live caption, clock, and status facts | Talk/End via Dial; tap orb or caption |
| 4 | **Settings** | Every device setting and setup task | First focusable row/card |

**Overlays and pushed screens (do not replace the anchor stack):**

- Quick Settings sheet (brightness, volume, speaker output, mic mute, Bluetooth status, night mode).
- Quick Actions sheet (start/end call, mute, output test, scan Bluetooth, control legend, sleep/standby).
- Output picker (Auto, Captions only, USB/ALSA devices, paired/connected Bluetooth speakers).
- Bluetooth speaker manager (scan, pair, connect, use, forget, retry).
- Muse pairing wizard and pairing window detail.
- Setup wizard (Welcome, Network check, Token check, Muse pairing, Speaker setup, Control tour, Done).
- Control Legend / Help (every button, wheel action, touch gesture, icon, and state).
- Standby / Ambient mode (dimmed face, clock, caption, wake on any input).
- Diagnostics, Network & USB, Display & Sound, Updates, About, Reset & Power.
- Confirm modal, error/recovery modal, toast.

**Navigation rules**

1. Presets 1–4 switch anchor screens directly. If an overlay is open, the preset
   closes the overlay and switches to the anchor.
2. Back closes the top overlay, then goes back one pushed screen, then returns
   from Settings sub-pages, then returns to Home, then ends an active call only
   when no overlay or sub-page is open. Long Back always returns Home (closing
   overlays and leaving a running call active).
3. Back never exits the app or reloads Chromium. Home is the root.
4. Switching tabs does not stop a call. Mute, timer, caption, and call state
   persist across tabs.
5. Opening a modal pauses global shortcuts that could change the underlying
   state; Dial selects the focused modal button, Back dismisses/cancels, and
   wheel moves between modal buttons.
6. Focus is visible whenever the user has moved it with the wheel or keyboard.
   Touch taps move focus to the tapped control. Focus never disappears behind a
   scrolling container.

### 3.2 Input event model required for the target grammar

The input reader now emits key down (value 1), key up (value 0), and wheel
deltas, and ignores key repeat (value 2). The daemon turns down/up pairs into
short press, hold threshold, and one-shot long press gestures. The simulator
sends the same down/up events:

```text
key_down(name, at_monotonic)
key_up(name, at_monotonic, hold_ms)
long_press(name)             fired once when hold_ms >= 750
wheel(delta, at_monotonic)   one detent step, clamped, with repeat suppression
```

- Short press: released before 750 ms (or no long-press handler registered).
- Long press: reaches 750 ms while held; fires once; release then does nothing
  for that gesture.
- Hold actions (momentary mute): key-down starts, key-up ends. If a latched mute
  is active, holding mute temporarily unmutes while held and re-latches on release.
- Double press is reserved for future use and is **not** required in Round 1;
  nothing in Round 1 depends on double-click timing.
- Wheel steps: a Settings focus move or value step per detent; scrolling uses a
  smooth step with acceleration only if hardware tests show it is needed.
- Simulator injects the same event shapes so long-press, hold, and focus paths
  are testable with the keyboard and Playwright.

### 3.3 Global physical control matrix

| Input | Idle / general screen | Call active (starting/listening/thinking/speaking) | Modal / overlay open | Pairing or Bluetooth busy |
| --- | --- | --- | --- | --- |
| **Dial short press** | If a focusable control has focus: activate it. Otherwise start conversation (Home) or open the focused default action. | If focus is on a call control (mute, end, output): activate it. Otherwise end conversation. | Activate focused modal button; Enter/Escape semantics follow button role. | Activate focused button; disabled controls give a short “Busy” reason. |
| **Dial long press** | Start conversation from any screen (global Talk). | End conversation immediately from any screen (global End). | Same as short press (confirm focused button; no hidden shortcut). | Cancel scan/connect if a Cancel button exists; otherwise no-op with message. |
| **Wheel turn** | Scroll the active pane. On Settings rows, move focus between controls; on Home, scroll cards and cycle focus only when focus is visible. | Scroll the active pane; if a volume slider or Quick Settings is open, adjust volume; otherwise scroll Chat/Face captions. | Move focus between modal/sheet buttons or adjust the focused slider. | Move focus across device rows / Cancel. |
| **Preset 1 short** | Go Home | Go Home (call stays active) | Close overlay; go Home | Go Home (pairing window stays open) |
| **Preset 1 long** | Open Quick Actions | Open Quick Actions | Open Quick Actions | Open Quick Actions |
| **Preset 2 short** | Go Chat | Go Chat | Close overlay; go Chat | Go Chat |
| **Preset 2 long** | Jump to latest reply; if Chat is open, open Chat actions (clear/export/copy help) | Same | Same after closing overlay | Go Chat |
| **Preset 3 short** | Go Face | Go Face | Close overlay; go Face | Go Face |
| **Preset 3 long** | Toggle Ambient/Standby mode | Toggle Ambient/Standby mode (call continues; wake on input) | Close overlay and toggle Ambient | Go Face |
| **Preset 4 short** | Go Settings | Go Settings | Close overlay; go Settings | Go Settings |
| **Preset 4 long** | Open Quick Settings | Open Quick Settings | Open Quick Settings | Open Quick Settings |
| **Back short** | Close overlay/sub-page; else go Home | Close overlay first; else end conversation | Cancel/close overlay | Close overlay; else go Home |
| **Back long** | Go Home and clear focus | Leave call active and go Home | Close overlay and go Home | Go Home |
| **Mute short** | Toggle latched microphone mute | Toggle latched microphone mute | Toggle latch only when no unsaved modal blocks it; otherwise button inside modal | Toggle latch (does not cancel Bluetooth) |
| **Mute hold** | While held: Round 1 toggles latch on release if hold < 750; long hold opens Sound panel. | Momentary mute while held (reverts to previous latch on release). | No hold action in modal. | No hold action. |
| **Touch tap** | Activate any visible control, chip, card, caption, orb, tab, or row | Same; tapping orb (Face) or Talk button ends; tapping caption opens/expands Chat | Activate modal button or tap outside only when modal allows dismiss | Same; disabled controls explain why |
| **Touch swipe** | Vertical drag scrolls pane; horizontal swipe switches Home ↔ Chat ↔ Face ↔ Settings; swipe down from top edge opens Quick Settings; swipe up from bottom edge closes sheet | Same; horizontal tab switch leaves call active | Vertical scroll list; swipe down/up closes sheet if dismissible | Same |
| **Touch long press** | On a card/row: open its detail or help; on empty background: open Control Legend | Same | No-op or help on label | Same |

### 3.4 Wheel and center-button focus model

1. **Default focus.** Home focus is the Talk button. Settings focus starts on the
   first focusable control in the first card. Chat and Face keep the wheel
   scroll model; their primary Talk/End action is still reachable by Dial press
   when no control is focused, by the visible button (Chat), or by tapping the
   orb (Face).
2. **Focus ring.** Turning the wheel on Settings moves focus across controls.
   Dial activates a toggle/button, or enters a cycle button. While a cycle button
   is focused, a second wheel gesture changes its value immediately and shows
   the new value. Dial long press always talks/ends.
3. **Scroll vs focus.** On Settings the focus ring moves first and the pane
   scrolls to keep it visible. On Home the pane scrolls; focus moves when the
   Talk button or a card action is selected after the pane reaches it.
4. **No hidden focus.** Focus ring uses a 2 px high-contrast outline, 3:1
   contrast, and is visible in all themes and reduced-motion mode.
5. **Touch sets focus.** Tapping a control moves focus to it, so the next Dial
   press repeats that control's action. This is the bridge between touch and
   physical use.

### 3.5 State grammar for pills, tones, and captions

| Tone | Meaning | Examples |
| --- | --- | --- |
| `ok` / mint | Active, linked, connected, healthy | Muse linked, USB tether, mic live, speaker connected |
| `accent` / violet | Temporary process or simulation | Pairing open, scanning, connecting, simulator |
| `live` | Streaming or actively changing | Mic live, live caption, live reply |
| `warn` / coral | Degraded, offline, needs attention, failed output | Not paired, mic error, speaker failed, Bluetooth offline, offline network |
| neutral | Standby or informational | Idle, not checked, captions only, hardware pill |

Every tone is paired with text and/or icon shape; color alone never carries
meaning. Every pill has an accessible name that includes its text.

---

## 4. Screen-by-screen specification

### 4.1 Global chrome (present on every anchor screen)

| Element | Current IDs | Behavior and target spec |
| --- | --- | --- |
| Brand mark and name | `.brand-mark`, `.brand-name` | Static brand anchor. Tapping it opens **About**. Looks like a small orb with a face state light. |
| Muse chip | `chip-muse`, `chip-muse-text` | Shows Simulator / Pairing… / Muse linked / Not paired. Tap opens Muse pairing card in Settings. Long press opens pairing detail. |
| Network chip | `chip-net`, `chip-net-text` | Shows Online / USB tether / iface / Offline / Network…. Tap opens Network & USB detail. |
| Microphone chip | `chip-mic`, `chip-mic-text` | Shows Mic live / Mic muted / Mic ready / Mic error / Sim mic. Tap toggles mute only when focus is on it? Round 1: tap opens Audio settings; mute stays on the Mute button/physical M key to avoid accidental taps. |
| Output chip | `chip-out`, `chip-out-text` | Shows Simulator / Speaker / Bluetooth / Captions / BT offline / Speaker failed. Tap opens Output picker. |
| Clock | `clock` | 24-hour local time, updates every second. Tap opens Standby/Ambient mode; long press opens Display & Sound. |
| Left rail tabs | `.rail-btn[data-tab]` | Home, Chat, Face, Settings with icon, label, and key number 1–4. Always visible on anchor screens; active tab has `aria-current` and mint indicator. |
| Rail dial hint | `.rail-foot` | Shows dial/wheel glyph and “Press dial” / “Long press to talk” hint. Tapping opens Control Legend. |
| Reconnect banner | `reconnect` | Appears only after the SSE stream is lost and retries fail; text names the daemon and offers retry guidance. |
| Toast | `toast` | Bottom-center transient message; info, warn, error styling; long messages wrap up to two lines; tap dismisses; screen reader live region announces it. |
| Boot splash | `boot`, `boot-orb`, `boot-text` | Orb pulse and starting text until first state arrives; fades in 320 ms; shows boot error and recovery path if daemon never answers. |

### 4.2 Home screen

**Purpose:** One screen that answers “can it hear me, is Muse connected, where
will sound go, is the network alive, and what did Muse last say?”

**Hero card**

| Element | Current IDs | Spec |
| --- | --- | --- |
| Animated orb | `.orb-wrap`, rings, `.face` | Reflects call phase and mute; tap orb toggles call; long press opens Control Legend; focusable. |
| Eyebrow | `hero-eyebrow` | “MUSE ON CAR THING” or demo variant. |
| State headline | `hero-state` | Verb-led state: Ready when you are, Connecting to Muse…, Listening, Thinking, Speaking, Muted, Couldn't connect, Not linked yet, Microphone is muted. |
| Helper copy | `hero-sub` | One sentence next action; hidden while a live Muse caption is shown. |
| Hero caption | `hero-caption` | Live reply text under the headline; scrolls if long; tap opens Chat at the live reply; caret animation while live. |
| Talk button | `talk-btn`, `talk-btn-text` | Primary action. Idle: Start conversation. Starting: Cancel. Active: End conversation. Shows microphone icon; large touch target; focusable. |
| Hero error | `hero-error` | Shows latest call/setup error with short next-step copy; never covers the Talk button. |

**Dashboard cards** (scrollable, each is tappable and focusable)

| Card | Current IDs | Data and states | Tap / long press |
| --- | --- | --- | --- |
| Conversation | `now-pill`, `now-timer`, `now-note` | Phase pill, elapsed/ended call timer, note (listening/thinking/speaking/muted/reason text). | Tap: focus call controls; long press: call detail. |
| Muse link | `dash-muse-pill`, `dash-muse-main`, `dash-muse-sub` | Pairing progress, Simulated, Linked + node id + SDK version, Not paired + reason + SDK token status. | Tap: Muse pairing card; long press: re-check status. |
| Microphones | `dash-mic-pill`, `dash-mic-main`, `dash-mic-db`, meter | Live/Standby/Muted/Error/Simulated, mic array summary, dBFS, level meter. | Tap: Audio settings; long press: input test. |
| Speaker output | `dash-out-pill`, `dash-out-main`, `dash-out-sub` | Simulator, Captions, Speaker, Bluetooth, Offline, Speaker unavailable/error. | Tap: Output picker; long press: test speaker. |
| System | `dash-sys-pill`, `dash-temp`, `dash-mem`, `dash-net` | Model, CPU temp, memory use, network interface/status. | Tap: Diagnostics; long press: system detail. |
| Last reply | `dash-last-pill`, `dash-last-reply` | Live/Final/Interrupted pill and latest reply text (3-line clamp; tap to open Chat). | Tap: Chat; long press: replay/read options if a speaker is active. |

**Home states:** boot/loading skeleton, offline network with captions and call
controls still usable, unpaired Muse with setup CTA that opens pairing, active
call with talking orb and caption, error banner with recovery action, no speaker
with captions-only copy, Bluetooth offline with reconnect CTA.

### 4.3 Chat screen

**Purpose:** Readable, scrollable, complete record of the conversation, live
captions, errors, and session events. It works with touch and wheel only.

| Element | Current IDs | Spec |
| --- | --- | --- |
| Side panel | `.chat-side`, `.orb-wrap.small` | Small orb mirrors phase/mute. Eyebrow “LIVE TRANSCRIPT”, state label, helper line, level meter. |
| Side Talk button | `chat-talk-text` | Start/End conversation; mirrors Home button label. |
| Main header | `chat-pill`, screen heading | Phase pill with same tone as Home; heading “Muse speaks”. |
| Empty state | `chat-empty`, `chat-empty-sub`, empty art | Empty art animates gently; text changes for unpaired vs ready; hidden as soon as any entry exists. |
| System entries | `transcript-list` `.msg-system` | Centered dividers for “Conversation started”, “Call ended.”, end reasons, pairing changes, output changes. |
| Muse messages | `.msg` / `.msg-avatar` / `.msg-body` / `.msg-text` | Live partial message has caret and no Final tag; completed message shows Final tone; interrupted message shows “interrupted” tag. |
| User messages | `.msg` | User side shows “You” label or distinct avatar; partial user entries are not shown unless transcript supports them. |

**Spec behavior**

- Wheel and vertical touch drag scroll the transcript. Chat auto-follows while
  the user is near the bottom; scrolling up stops auto-follow and shows a
  pinned “Jump to live” button when new words arrive.
- Tapping a Muse message expands it inline if clamped and offers “Replay” when
  a speaker is connected; tapping the live message opens nothing destructive.
- Preset 2 long press: scroll to latest reply, or if already at the bottom, open
  Chat actions (Copy last reply, Clear transcript with confirm, Save snapshot
  to `/var/lib/musething/export` if storage write is available). Clipboard copy
  must show a toast because there is no visible paste target.
- Transcript retention: keep the current daemon-lifetime transcript and persist
  the last N entries (default 100) across restarts if privacy setting allows;
  Clear transcript removes both memory and saved history. Secrets must never
  appear in transcripts.
- Long replies wrap and scroll; no horizontal scrolling; empty state never
  blocks the start button.
- Error messages appear as system entries and the caption area shows the same
  short reason.

### 4.4 Face screen

**Purpose:** The expressive “Muse charm” surface and the best screen for a desk,
kitchen counter, or car mount: big face, live caption, clock, and device facts.

| Element | Current IDs | Spec |
| --- | --- | --- |
| Giant orb | `.orb-wrap.giant`, `.ring-a/b/c`, `.face` | Breathing idle, fast pulse listening, dots thinking, mouth bars speaking, droopy eyes muted. Tap orb toggles call; long press enters Ambient mode; focusable. |
| Caption panel | `face-caption`, `face-caption-tag`, `avatar-caption` | Eyebrow “AVATAR CAPTION”, tag Live/Interrupted/Error, large 14 px caption with scroll, hint style for state prompts, error color for failures. Tapping caption opens Chat at the live reply. |
| Clock and date | `face-clock`, `face-date` | Big mono 24-hour clock, weekday/month/day; updates every second; tap enters Standby/Ambient mode; long press opens Display & Sound. |
| Phase row | `face-phase-text`, `.phase-dot` | Phase label and tone-colored dot; never color-only. |
| Facts grid | `face-muse`, `face-mic`, `face-out`, `face-net` | Muse state, Mic state, Speaker output short label, Network short state. Tapping a fact opens its settings/detail (Muse pairing, Audio, Output picker, Network & USB). |
| Control hints | `.face-hints` | Always shows current active physical hints: Dial talk/end, Wheel scroll, M mute, plus “Back” or “Long press dial” when focus is active. Tap opens Control Legend. |
| Optional overlay | — | In Ambient mode: dim background, hide hints and facts, keep face, clock, date, and latest caption; any press/touch wakes the normal Face screen. |

**Face states:** idle face with prompt caption; listening with rings pulsing
and caption prompt; thinking with dots and working copy; speaking with mouth
bars, live caption, and audio route; muted with droopy eyes and mute notice;
error with short caption and chat link; offline with fact “Offline”; no speaker
with speaker fact “Captions only”; Bluetooth offline with “Captions only” plus
reconnect CTA on tap.

### 4.5 Settings screen

Settings is a two-column card grid at 800×480 with full-width setup cards. Every
control is reachable by touch and by wheel focus + Dial. Cycle buttons show the
current value and advance through choices; the helper text explains what the
next value means. Every destructive action uses a confirm modal.

#### 4.5.1 Muse pairing card (existing, enhanced)

| Element | Current IDs | Spec |
| --- | --- | --- |
| Pill | `set-pair-pill` | Simulator / Pairing open / Opening… / Linked / Not paired, with tone. |
| Description | `set-pair-desc` | Sim demo copy, Muse problem, linked node summary, or pairing instruction. |
| Pairing window | `pair-window`, `pair-ble-name`, `pair-countdown` | Shows BLE name and mm:ss countdown while open; visible on all screens via Muse chip. Timer turns warn tone under 30 seconds. |
| Note | `set-pair-note` | Error or last outcome; error tone for failures, ok tone for paired. |
| Actions | `pair-btn`, `pair-btn-text`, `pair-refresh-btn` | Pair with Muse / Pair again / Pairing open… / Opening…; Refresh status re-reads Muse state and Bluetooth. Disabled while open/busy or blocked by active call/Bluetooth setup. |
| Steps | `pair-steps` | Three short steps; hidden when paired; add “Open Muse app → Devices → Developer mode” hint and a “Pairing takes up to 5 minutes” line. |
| Token hint | `token-hint` | Missing SDK token, missing SDK, invalid token, or hidden when ready. Long press opens setup help with exact `musething-setup --sdk-token` command and SSH/network instructions. |

Target additions: show Bluetooth adapter state (on/off/missing), allow “Cancel
pairing window” without waiting for timeout, show re-pair confirmation, and link
to a Pairing Troubleshooting sheet (BLE advertising, phone Bluetooth reset,
fallback pairing on another Linux host).

#### 4.5.2 Audio card (existing, enhanced)

**Now (volume and speaker test):** the Audio card has a stepped Volume control
(0–100% by 10) with separate saved values for Bluetooth and USB/ALSA outputs,
plainly disabled with “Captions only” when no speaker is active. Output picker
and Test speaker buttons sit under the Speaker row. Real output volume and
`aplay` chime level remain **Validate**.

| Element | Current IDs | Spec |
| --- | --- | --- |
| Pill | `set-audio-pill` | Simulated / Muted / Live / Error / “4 mics”. |
| Microphone row | `set-mute-sub`, `set-mute-btn` | Mute/Unmute button with `aria-pressed`; sub line shows live/muted/error/sim copy. Tapping physical M updates this row and shows a toast. |
| Mic gain | `set-gain-btn` | Cycles 0, 6, 12, 18 dB. Target: show a short “louder/quieter” hint and preview current dBFS. |
| Noise gate | `set-gate-btn` | Cycles Open, Medium, High. Target: helper text explains each threshold. |
| Speaker row | `set-out-sub`, `set-out-btn` | Cycles Auto → Captions only → each paired/connected Bluetooth speaker → each USB/ALSA device. Sub line shows Auto target, selected device, Bluetooth offline fallback, or failure. Tapping and holding opens Output picker with full names and Test speaker. |
| Audio note | `.setting-note` | Explains no built-in speaker, captions always on, Bluetooth/USB options, fallback. Target note updates dynamically to the active route. |
| New: Volume | — | 0–100% software/output volume slider or stepped 10% values, persisted. Adjustable with wheel while focused, speaker test tone, and per-output volume memory for Bluetooth vs USB. |
| New: Speaker test | — | Plays a 1-second chime/test phrase through the selected output, or shows “Captions only — connect a speaker” if none; logs result. |
| New: Input test | — | Separate screen showing four channel levels or a live waveform, RMS/dBFS, detected speech/noise, mute state, and a “microphones look good / check USB host or ALSA” message. |

#### 4.5.3 Conversation card (existing, enhanced)

| Element | Current IDs | Spec |
| --- | --- | --- |
| Timeout pill | `set-timeout-pill` | Shows current quiet-call timeout (e.g., 90 s). |
| Quiet timeout | `set-idle-btn` | Cycles 30 s, 1 min, 1.5 min, 3 min, 5 min. Explain “Ends a quiet call; choose 5 min for slow talkers.” |
| Mute row | `.key-hint` | Shows M key hint; tap opens hint about hold-to-mute. |
| New: Overall limit | — | Read-only or cycle 30/60/90 min (current default 3600 s) so users understand maximum call length. |
| New: Captions | — | “Captions always on” status, caption text size Small/Medium/Large, caption speed/line hold, and option to keep last reply on Face. |
| Note | `.setting-note` | “Call settings apply to the next conversation.” Add note that Bluetooth/output tests end before a call starts. |

#### 4.5.4 Bluetooth speaker card (existing, enhanced)

| Element | Current IDs | Spec |
| --- | --- | --- |
| Pill | `set-bt-pill` | Simulator / Scanning… / Connecting… / Pairing… / Unavailable / Connected / N found / Not checked. |
| Description | `set-bt-desc` | Sim copy, problem text, list instruction, or empty instruction. |
| Scan button | `bt-scan-btn`, `bt-scan-text` | Scan for speakers / Scan again / Scanning… / Bluetooth busy…. Disabled while simulated, scanning, or busy. Target: becomes “Cancel scan” while scanning and stops discovery cleanly. |
| Note | `set-bt-note` | Error, scan result, scanning hint, or empty-list hint; tone classes. |
| Device list | `bt-list` | Rows with name, state (Connected · in use / Connected / Paired · not connected / Found · ready to pair / Connecting…), and action button (In use / Use / Connect / Pair & use). Each row has an overflow/menu or long-press menu for Forget, Rename, Test speaker, Disconnect. |
| Empty state | `set-bt-empty` | Simulator text or “No Bluetooth audio devices yet…” with pairing-mode instruction. |
| Help text | `set-bt-help` | A2DP source explanation, USB-C hub/splitter advice, and coexistence note: Muse BLE pairing and Bluetooth audio share the radio; setup is blocked while Muse pairing is open and vice versa. |

**Now:** connected rows offer **Disconnect**; the selected row also offers
**Test**; paired rows offer **Forget** with a second-tap confirmation;
disconnect keeps the saved selection but marks it offline with captions
fallback, and Auto skips it. Scan toggles to **Stop scan** and reports the
result. The last speaker auto-reconnects on boot when output is Auto or that
speaker. Pair aliases save and appear in lists/output; rename is available
through `rename_bluetooth` until on-screen text entry exists. Paired non-audio
devices show a phone-audio hint (`other_paired`). **Remaining:** rename text
entry, real BlueZ validation of Forgetting/auto-reconnect, and hardware
verification.

#### 4.5.5 Controls card (existing, enhanced)

| Element | Current IDs | Spec |
| --- | --- | --- |
| Pill | `.pill` in Controls header | “Hardware” on device, “Simulator” in demo. |
| Control rows | `.controls-grid` | Six visible rows: Dial, Wheel, 1–4, Mute, Back, Touch. Target adds long-press variants and center-button focus explanation. Each row is tappable to open the Control Legend at that action. |
| Input note | `set-input-note` | Device: evdev grab explanation. Simulator: keyboard map. Add “Wheel moves focus in Settings; press Dial to select; long press Dial to talk/end.” |

#### 4.5.6 Hardware & system card (existing, enhanced)

| Element | Current IDs | Spec |
| --- | --- | --- |
| Pill | `set-hw-pill` | Car Thing (or Simulator). |
| Microphone | `set-mic-device` | Simulated 24 kHz, or real device + channels + rate. Tapping opens Input test. |
| Network | `set-net` | Interface · IP or “No network route”. Tapping opens Network & USB detail. |
| Muse node | `set-node` | Node id, demo id, or dash. Tapping opens Muse pairing. |
| Input devices | `set-inputs` | Detected evdev names or “Waiting for gpio-keys and rotary”. Missing input devices are a diagnostic warning with a link to troubleshooting. |
| Daemon | `set-version` | Version + uptime. Long press opens Diagnostics. |
| New rows | — | Storage free, CPU temperature/load, SDK version, Bluetooth firmware/radio state, image update channel, last boot time. |

#### 4.5.7 New Settings cards and sub-screens

**Display & Sound card**

- Brightness: 10–100% in steps, persisted; if backlight sysfs is missing, show
  “Software dim only” and use an overlay dim layer with a Validate note.
- Night mode: Off / Auto schedule / On; warm palette and lower brightness.
- Screen timeout / Ambient schedule: 1, 5, 15, 30 min or Never; screen enters
  dimmed Ambient mode on inactivity when no call is active; any input wakes.
- Captions: size, contrast, live caret on/off, keep latest caption on Face.
- Motion: Full / Reduced (system preference still overrides); Reduced stops
  loops and uses simple fades.
- Sound cues: Off / Calls only / All; volume preview; requires a connected
  speaker. Captions always remain primary.

**Network & USB card**

- Current mode: Device (USB gadget network) or Host (USB host devices).
- Interface, IP, default route, online probe result, USB gadget IP, last check.
- Buttons: Re-check network, Show USB role help, Switch to host mode, Switch to
  device mode. Switching uses the BSP role helper and requires a confirm modal
  and reboot; show exactly what will be lost (USB SSH/network vs USB DAC).
- Copyable setup text for host-side internet sharing. No secrets stored here.

**Diagnostics card**

- Sections: Muse (SDK version, token present/valid, node, pairing, state),
  Audio (mic path, levels, speaker device, failure count), Bluetooth (adapter,
  powered, discovery, connected devices, BlueALSA service), Input (device names,
  grabbed flags), Network (route/online), System (temp, memory, load, uptime,
  storage), Services (musethingd, bluealsa, bluetooth, weston, chromium).
- Actions: Copy diagnostics summary, Save diagnostics file to export folder if
  available, Restart daemon (confirm), View recent log lines (tail with no
  secrets), Open Control Legend.
- Every failed check shows a plain sentence and a “What to do” link.

**Updates card**

- Current image version, slot/boot state, update channel, last update check.
- Check for updates (when OTA service is configured), install with progress,
  reboot prompt with confirm, rollback note. If OTA is not configured, explain
  how updates work (flashthing/USB) without pretending to check the internet.

**About & Help card**

- About Muse Thing: version, build date, license, SDK version, repository link
  text, node id, product promise line.
- Open Control Legend, Setup Guide, Safety & Privacy, Troubleshooting checklist.
- Factory reset: clears settings, Muse pairing/token? (two levels: Reset
  settings only vs Full reset with token removal), requires typing/confirm
  gesture, never removes image or logs without explicit warning.

**Reset & Power card**

- Restart daemon, reboot device, power off (if supported and confirmed), and
  Factory reset. Buttons are disabled or explain why in simulator.
- A “Safe exit” option releases input grabs and stops kiosk? Only if a service
  path exists; otherwise do not expose.

---

## 5. Overlays, wizards, and system screens

### 5.1 Quick Settings sheet

Opened by **Preset 4 long press**, a swipe down from the top edge, or tapping
the Output/Network chips (context section highlighted). 800×480 bottom sheet
with large focusable rows:

1. **Brightness** slider with Sun/Moon icons and % value; wheel adjusts.
2. **Volume** slider with Speaker/Mute icons; disabled with “Captions only”
   when no speaker is active.
3. **Speaker output** row showing current route; Dial opens Output picker.
4. **Microphone mute** toggle; shows latched/momentary hint.
5. **Bluetooth** status row; Dial opens Bluetooth speaker manager.
6. **Night mode** toggle and **Ambient** toggle.

Wheel moves focus; wheel on a slider changes the value; Dial toggles/opens;
Back or swipe up closes and restores focus to the control that opened it. A
small “Control Legend” link sits in the sheet footer.

### 5.2 Quick Actions sheet

Opened by **Preset 1 long press** or tapping the Home orb area long press.
Shows a compact grid/list of the most useful actions: Start/End conversation,
Mute, Test speaker, Scan Bluetooth, Open Control Legend, Enter Ambient mode,
Open Settings.

### 5.3 Output picker

**Now (simulator and fake backend):** a radio-style list with full names,
`plughw` ids, Bluetooth state and MAC tail, check marks with “In use”,
“Offline — captions fallback” for a disconnected selected speaker, Connect
progress/error reasons, Scan, Refresh devices, and “Test these speakers” with
visible success/failure/captions result. Simulator disables Scan and shows
captions-only state. Real Bluetooth connect and speaker chime remain
**Validate**.

A radio-style list of all outputs:

- Auto (text: “Connected speaker, then USB DAC, then card 0”).
- Captions only (no audio; captions always).
- Each USB/ALSA device with full card name and `plughw:CARD,DEV` small text.
- Each paired/connected Bluetooth speaker with name, state, and MAC tail.
- “Scan for Bluetooth speakers…” and “Refresh devices” actions.

Current selection has a check mark and “In use”. Selecting a Bluetooth speaker
that is not connected triggers connect and shows progress; failure shows the
daemon reason and keeps captions. Disconnected Bluetooth is never shown as
active; the picker shows “Offline — captions fallback” when selected. A “Test
these speakers” row plays a short chime if a speaker is active. Wheel moves
selection; Dial selects; Back closes.

### 5.4 Setup wizard

**Now (simulator and fake backend):** six steps with saved progress, skip,
back/next, close/resume, finish toast, and replay from Settings → Setup &
help. Pairing and speaker buttons are hidden in simulator mode, which shows
honest simulator status. Hardware-dependent pairing, speaker scanning, and
"Try it now" highlights remain **Spec/Validate**.

First boot or “Run setup guide” from Help opens a 6-step wizard. Each step has a
clear title, short explanation, live status, one primary action, and Skip where
safe:

1. **Welcome.** What Muse Thing does, captions-first promise, physical control
   overview; “Start setup” / “I’ll explore first”.
2. **Power & network.** Explain the single USB-C port. Show device vs host mode,
   current interface/IP, online probe, and the host internet-sharing hint. Link
   to Network & USB help. If offline, allow Continue to pairing for offline
   setup checks.
3. **SDK token.** Show whether `/var/lib/musegadget/sdk_token` is present and
   valid. If missing, show the exact command `musething-setup --sdk-token
   'mgst_…'` over SSH/UART and a Refresh button. Never display the token.
4. **Muse pairing.** Explain Developer mode in the Muse app, open a pairing
   window, show BLE name, 5-minute countdown, and live result. Allow Skip.
5. **Speaker.** Explain no built-in speaker; list USB DACs and Bluetooth
   speakers; Scan; Connect; Test speaker; allow “Captions only is fine”.
6. **Control tour.** Four cards: Dial short/long, wheel, presets short/long,
   Back/Mute/touch. “Try it now” buttons highlight and exercise each control.
   Finish -> Home with a success toast and “Replay tour” link in Help.

### 5.5 Standby / Ambient mode

- Triggered by **Preset 3 long press**, tapping the clock, or inactivity timeout
  when enabled.
- Screen shows giant face (idle/speaking/error), clock, date, and latest
  caption; top bar and rail are hidden; brightness drops to the configured
  ambient level.
- Any button, wheel step, or touch wakes the previous screen. A call that was
  active stays active; wake does not end it.
- A small hint says “Press any button to wake” until the first interaction; no
  icon blinks forever.

### 5.6 Control Legend / Help

**Now:** a scrollable reference with three tabs: **Buttons**, **Wheel & Touch**,
**Status & icons**. The rail footer, Face hints, and Controls card are tappable
entry points; Preset 2 long press and the Help/Setup card open it too. Tab
buttons are focusable and Dial-selectable.

A scrollable reference with three tabs: **Buttons**, **Wheel & Touch**,
**Status & Icons**. It lists the exact short/long/hold behavior from Section 3,
the focus rules, all tones and icons from Section 6, and “What to do” tips for
common errors. Opened from rail dial hint, Face hints, Controls card, Preset 2
long press, and Help card.

### 5.7 Confirm modal, errors, and recovery

- Confirm modal: title, one-sentence consequence, Cancel focused by default,
  danger button on the right. Dial activates focused button; Back cancels.
- Error modal: used only when a screen cannot function (daemon unreachable,
  severe misconfiguration). Shows short reason, next action, and Close/Retry.
- Non-blocking errors stay as toasts, card notes, and hero/caption text; never
  hide the Talk button or the active call state.
- Boot failure: splash shows “Muse Thing could not start” with service status,
  log hint, and Retry button; Chromium reconnect banner retries SSE every 2 s
  with visible attempt count.

### 5.8 Power, update, and reset screens

- **Update progress:** checks, download/verify, install, reboot required. Blocks
  call start during install with a clear warning; captions remain visible.
- **Restart daemon / Reboot:** confirm modal explains active call will end and
  the screen will reconnect.
- **Factory reset:** two-step confirm; lists exactly what is erased (settings,
  pairing, token, transcript history) and what remains (image, logs until
  cleared).

---

## 6. Icons, visual language, animation, and sound cues

### 6.1 Visual language

- **Palette:** dark navy/ink background, mint accent for healthy/live, violet
  for in-progress/simulated, coral for warnings/errors, soft blue-gray muted
  text. Existing CSS custom properties are the source of truth.
- **Typography:** system sans for labels and copy, monospace for clocks,
  timers, dBFS, IPs, versions, and MAC tails. Never below 10 px on device;
  captions 14 px on Face and 12–14 px on Home/Chat with a Large option.
- **Shape:** rounded cards (14–18 px), pill chips, soft borders, subtle inner
  glow; no hard drop shadows on the device screen.
- **Layout:** fixed 800×480 canvas, safe padding, rail 68 px wide, top bar 42 px
  high. Touch targets at least 44×44 px where possible; cycle buttons at least
  36 px high. Nothing interactive overlaps the boot/reconnect/toast overlays.
- **Density:** Home shows all key status without scroll at 800×480; Settings
  scrolls with focus kept visible; no horizontal scrollbars.
- **Contrast:** body text at least 4.5:1 on its background, large text and
  icons at least 3:1; focus ring 3:1; never rely on color alone.

### 6.2 Icon inventory (current and target)

Every icon is paired with a text label or accessible name. Decorative icons
(orb rings, empty-state bars, brand mark) are marked decorative and hidden from
assistive tech unless they carry state.

| Icon / glyph | Where used now | Meaning and target action |
| --- | --- | --- |
| Brand orb mark | Top bar `.brand-mark` | Brand; tap opens About; glows with phase tone. |
| House outline | Rail Home, Preset 1 | Home tab; active mint bar. |
| Speech bubble | Rail Chat, Preset 2 | Chat/transcript; badge dot if a live reply arrives while away (target). |
| Face circle | Rail Face, Preset 3 | Face/Ambient screen. |
| Slider lines | Rail Settings, Preset 4 | Settings; small dot when setup is incomplete (target). |
| Dial/wheel ring | Rail foot | Physical dial hint; tap opens Control Legend. |
| Microphone | Talk button, mic facts, Audio header | Start/end call and microphone state; mute badge overlay when muted. |
| Small phase dot | Chips, phase rows, pills | State indicator; paired with text; pulses only for live states. |
| Empty chat bars | Chat empty art | Decorative animated bars; hidden from screen readers. |
| Speaker icon | Speaker card/picker (target) | Output route; slash when captions only/offline. |
| Bluetooth rune | Bluetooth card, chips (target) | Bluetooth status; connected/offline/scanning variants via badge, not different unlabeled icons. |
| USB plug | Network & USB card (target) | Device vs host role and USB tether. |
| Link/chain | Muse pairing card (target) | Linked vs not paired. |
| Key/token | Token hint (target) | SDK token missing/invalid; never displays the token itself. |
| Sun / moon | Display & Sound (target) | Brightness and night mode. |
| Gear/wrench | Diagnostics card (target) | Service and health details. |
| Arrow down / check / X | Sheets, player controls, caps and modals | Download/update, confirm, close/cancel. |
| Warning triangle | Error notes, offline states | Warning/error; always paired with text. |
| Clock | Header clock, timers | Time, standby; tap opens Ambient. |
| Backspace arrow | Control Legend (target) | Back button and return Home. |
| Mute speaker | Mute held/quiet mode (target) | Momentary/latched mute distinction. |
| Play/replay | Last reply / Chat (target) | Replay last reply when a speaker is connected; disabled with reason otherwise. |
| Chevron | List rows and settings sub-pages | Row opens detail; rotate 90° when expanded. |
| Focus ring | Wheel/keyboard focus | Visible focus, not tappable, never hidden. |

Icon rules: 24 px grid for rail/chips, 18–20 px inside cards, 16 px in dense
lists; 1.8–2 px stroke; currentColor; active tab uses mint, warning uses coral,
simulated/in-progress uses violet. No icon-only control without an accessible
name; no icon appears without a function or state meaning.

### 6.3 Animation and motion inventory

All animations respect `prefers-reduced-motion` and the in-app Reduced motion
setting. Reduced mode keeps only short opacity/color changes and never hides
state transitions.

| Animation / keyframe | Current trigger | Spec |
| --- | --- | --- |
| `boot-pulse` | Boot splash orb | Gentle pulse while waiting for first state; stops on load or error. |
| `ring-spin` / `ring-spin` reverse | Orb rings, idle | Slow decorative orbit; stops in reduced motion. |
| `face-breathe` | Orb face, idle | Soft breathing; calm cadence; stops when speaking/muted. |
| `face-sway` | Idle face | Slight sway; optional with reduced motion off. |
| `ring-pulse` | Listening/speaking rings | Faster pulse to signal active audio; paired with phase text. |
| `dots` | Thinking mouth | Three-dot typing loop; status text says Thinking; reduced mode uses static dots. |
| `speak-bars` | Speaking mouth bars | Animated bars; reduced mode uses static bars. |
| `blink` | Idle eyes | Slow blink; stops in reduced motion. |
| `bars-bounce` | Empty Chat art | Gentle bars; hidden for reduced motion. |
| `dot-pulse` | Live chips/dots | Soft pulse for live/live-caption states; never the only live signal. |
| `caret` | Live captions and partial messages | Blinking caret; static caret in reduced mode. |
| `toast-in` | Toast appear | 180 ms slide/fade; content readable immediately. |
| `meter-fill` | Mic level/playback | 90 ms width transition; level also shown in dBFS text. |
| Pairing countdown ring | Pairing window (target) | 5-minute arc/seconds; color changes under 30 s; reduced mode shows text only. |
| Scan radar / spinner | Bluetooth scan (target) | Rotating arc or three dots beside “Scanning…”; never blocks Cancel. |
| Connecting progress | Bluetooth connect (target) | Row-level progress and pending label; Switch to explicit error after timeout. |
| Focus ring | Wheel/keyboard focus (target) | Static 2 px outline; short 120 ms fade only; no glow loop. |
| Sheet/modal transition | Quick Settings, sheets (target) | 180 ms slide/fade up; no bounce; instant in reduced mode. |
| Screen change | Preset/tab change | 150 ms crossfade optional; reduced mode instant. |
| Caption update | Streaming text | Text updates without layout jump; scroll to newest line inside caption panel. |
| Update/install progress | OTA (target) | Honest progress bar; indeterminate spinner until a real percentage exists. |
| Ambient dim | Standby/Ambient mode (target) | 400 ms dim; any input restores brightness over 150 ms. |

**Motion rules:** no animation may delay a button response, block touch,
consume more than a small share of CPU on the S905D2, or run when the screen is
in Ambient mode (except slow face breathing). Phase changes must read instantly
even if animations are disabled.

### 6.4 Sound cues

Sound cues play **only** when a speaker route is active; they never replace
captions. When no speaker exists, the same event produces a toast, pill, or
caption change instead.

| Cue | When | Target behavior |
| --- | --- | --- |
| Soft wake/start tone | Call starts listening after ready | Optional, 80–120 ms gentle chime; muted by Sound cues Off. |
| End tone | Call ends | Short lower chime; not played if call failed with abrupt error? Use distinct error two-tone. |
| Mute click | Mic mute toggled | Very soft click when speaker active? Default Off to avoid noise; show toast instead. |
| Error tone | Preflight or output failure | Two short low notes; never harsh; captions and toast always accompany. |
| Pairing success tone | Muse or Bluetooth pairing succeeds | Short rising pair; optional. |
| Speaker test tone | “Test speaker” action | 1-second pleasant chime or short synthetic “Speaker ready” phrase; must report success/failure visibly. |
| Timer/alert chime | Round 2 timers (future) | Repeating soft alarm with Stop via any button; needs speaker or captions. |

Cue audio is synthesized locally (small PCM WAV or generated samples) and sent
through the same `AplayOutput`/voice-output gate so it never overlaps Muse
speech and never plays during half-duplex listening unless it is a user-triggered
test. Volume follows output volume. Implementation must avoid blocking the call
thread and must fail silently to captions/toast.

---

## 7. End-to-end user workflows

Each workflow lists the happy path, visible feedback, and failure recovery.
“Now” steps exist in the current code; “Spec” steps are target work.

### 7.1 First boot, setup, and onboarding

1. **Flash and boot.** User flashes the image and powers Car Thing over USB-C.
   Boot splash shows orb and “Starting Muse Thing…”. Weston opens Chromium
   after `/api/health` answers.
2. **Welcome / Setup wizard** (Now in simulator for auto-open, progress, skip,
   resume, and replay; hardware pairing/speaker actions **Validate**). Wizard
   explains captions-first voice, controls, and the single USB-C port tradeoff.
3. **Network.** Network probe reports interface/IP/online. If offline, the
   wizard shows the device-mode internet-sharing hint or host-mode USB Ethernet
   instructions. A user can skip and fix later; Home chip stays Offline.
4. **SDK token.** Token hint shows missing/valid. User runs
   `musething-setup --sdk-token 'mgst_…'` over SSH/UART, then taps Refresh
   status (or wizard Refresh). Token is never printed.
5. **Muse pairing.** User opens Muse app → Settings → Devices → Developer mode →
   Allow community devices. User taps Pair with Muse. UI shows BLE name and
   5-minute countdown. User adds gadget in Muse app and picks the network shown.
   Success: Linked pill, node id, toast. Failure: error note, retry; BLE
   fallback link if hardware radio cannot advertise.
6. **Speaker setup.** User sees no built-in speaker. Wizard lists Bluetooth
   speaker scan and USB DAC instructions. User pairs/connects a Bluetooth speaker
   or chooses Captions only. Test speaker confirms route.
7. **Control tour.** Four cards exercise Dial, wheel, presets, Back/Mute, and
   touch. User finishes to Home; a “Replay tour” link stays in Help.
8. **First call.** User presses center Dial or Talk button. Orb transitions
   starting → listening → thinking → speaking; live captions stream; audio
   plays if speaker is active; transcript collects all turns.

**Acceptance:** after setup, Home shows Muse linked, network online (or clear
warning), speaker/captions route, and the Talk button ready.

### 7.2 Daily glance and ambient use

1. User wakes the screen (any input). Face or Home shows time, face state,
   latest caption, mic, speaker, and network.
2. User taps the clock or holds Preset 3 to enter Ambient mode. Screen dims to
   the face, clock, date, and latest caption; no chrome distracts.
3. A call arrives from user input: wake first, then press Dial. Captions and
   face update while in Ambient; audio plays if speaker is active.
4. After inactivity timeout, screen returns to Ambient if enabled. Any button,
   wheel step, or touch wakes it without ending a call.

### 7.3 Conversation workflow

**Start:** center Dial short press (or Talk button, or long Dial from any
screen). Preflight checks: not already active, no open pairing window, no
Bluetooth connect busy, Muse pairing valid. On failure, error pill, hero error,
caption error, and toast; call does not start.

**While active:**

- **Listening:** orb/rings and mic meter show input; user speaks; silence above
  idle timeout ends the call (reason: idle timeout).
- **Thinking:** working state and Thinking pill; mic frames stop driving display
  meter if muted; spinner/dots animate.
- **Speaking:** live captions stream on Home and Face; Chat appends Muse bubble;
  audio writes to selected output; if speaker fails, ResilientOutput catches it,
  toast warns, call stays active with captions.
- **Mute:** short M or touch Mute latches mic mute; orb droops, chip says Mic
  muted, caption notices. Hold M for momentary mute (Spec).
- **Interrupt / end:** center Dial short press ends when no control focused;
  Back ends when no overlay/sub-page is open; on-screen End conversation button
  always works; long Dial ends from anywhere.

**End:** call ends, timer stops, transcript gets system “Call ended.” with reason,
captions keep last reply as Interrupted if playback was flushed early. Home
shows Idle/any end reason; Face returns idle face.

**Recovery:** backend error, mic error, no network, unpaired Muse, token problem
all produce an explicit error code, readable text, and retry path. No silent
failures.

### 7.4 Bluetooth speaker workflow

1. Put speaker in pairing mode. Open Settings → Bluetooth speaker (or Quick
   Settings → Bluetooth). Tap Scan. Button changes to Scanning…/Cancel; pill
   Scanning…; note explains ~8 s wait; Discovered audio outputs appear sorted
   connected → paired → name.
2. Tap **Pair & use** for unpaired speaker, **Connect** for paired speaker, or
   **Use** for already connected speaker. Row shows Connecting… and disables
   conflicting actions. Daemon runs pair → trust → connect → poll; on success
   saves `bt:AA:BB:CC:DD:EE:FF`, toast “Connected to <name>…”, pill Connected,
   output card shows Bluetooth.
3. Failure: specific reason (not found, pairing failed, did not connect,
   service not running, busy). Output setting remains saved but display falls
   back to captions; row remains actionable for retry.
4. Disconnect/power off speaker: Home chip shows BT offline warn; speaker card
   says “Bluetooth speaker offline” and “Captions stay on. Reconnect the speaker
   in Settings.”; Face says Captions only; auto routing skips offline Bluetooth
   and may use USB DAC/card 0.
5. Switching speaker: select Use on another connected/paired row; output updates
   and toast confirms. Forget (Spec): confirm modal removes pairing/trust and
   clears output selection if it was selected.
6. Scanning and connecting are blocked during a call and while Muse pairing is
   open; call start is blocked while a speaker connect is in progress. All show
   plain reasons.

### 7.5 USB DAC and USB role workflow

1. User reads Settings → Network & USB explanation before switching roles.
2. With a powered OTG hub, USB DAC (and optionally USB Ethernet), user selects
   **Switch to host mode** (Spec) or runs `superbird-usb-role persist host`
   (Now docs) and reboots. Device UI explains USB SSH/gadget network will drop.
3. On boot, daemon detects playback devices; Settings Speaker row and Output
   picker list `plughw:CARD,DEV`; Auto prefers non-card-0 USB DAC after connected
   Bluetooth. Test speaker plays chime. Call audio plays through DAC; captions
   remain.
4. Unplug DAC or failure: ResilientOutput warns, falls back to captions, call
   stays active.
5. Switch back to device mode with `superbird-usb-role persist device` or UI
   confirm + reboot; USB network/SSH returns. Speaker system explains tradeoff
   again.

### 7.6 Muse pairing, re-pairing, and token errors

- **Pairing open:** Pairing window shows BLE name and countdown; all screens
  show Muse chip Pairing…; Bluetooth scan/connect actions disabled with reason;
  call start blocked with “Pairing is open. Finish pairing first.”
- **Timeout/expiry:** window closes; note says expired; Pair again restarts.
- **Already paired:** button says Pair again; confirm modal explains re-pair
  replaces pairing; after success node id updates.
- **Missing/invalid token:** token hint, Setup wizard step, and error copy explain
  exact command; Pair button disabled until token valid.
- **Muse cloud/network failure:** call preflight error shows message, error code,
  caption error, and chat system entry; no false “listening”.

### 7.7 Settings, history, diagnostics, and reset workflows

- **Change a setting:** touch control or focus it with wheel + Dial; change saves
  atomically; UI updates immediately; toast confirms where useful; next call uses
  new setting. Invalid values are impossible through UI and rejected by API.
- **Review transcript:** Chat scrolls with wheel/touch; Preset 2 long jumps to
  latest or opens actions; Clear transcript confirms; persistent history obeys
  privacy setting.
- **Diagnostics:** open from Hardware & system or Home System card; each failed
  check shows sentence + next step; Copy diagnostics puts a redacted text
  summary on clipboard/toast; Save writes to export path if available.
- **Factory reset:** Settings → About/Reset → two-step confirm → daemon stops
  call, clears settings/transcript/pairing/token per chosen level, reboots or
  returns to Setup wizard.

### 7.8 Simulator and host workflow

`python3 -m musething --sim --host 0.0.0.0 --port 3000` mirrors every screen and
control. Keyboard: 1–4 presets, arrows wheel, Space/Enter Dial, M mute, Backspace
back; simulator shows Simulator chips; Bluetooth card clearly says simulated;
all setup and error states reachable through API or demo controls for testing.
Screenshots and preview checks use 800×480 viewport. No hardware-only behavior
is faked as real; simulated states are clearly labeled.

---

## 8. Detailed functional requirements and gap list

Priorities: **P0** required for a complete Round 1 experience; **P1** strongly
valuable polish; **P2** future/Round 2. Status: **Now**, **Spec**, **Validate**.

### 8.1 Input, focus, navigation, and controls

| ID | Priority | Requirement | Status / gap |
| --- | --- | --- | --- |
| FR-IN-01 | P0 | Presets 1–4 short switch Home/Chat/Face/Settings; all tabs show active state and key labels. | Now; add long-press actions and focus preservation. |
| FR-IN-02 | P0 | Dial short press activates focused control, otherwise starts/ends call; long press starts/ends call globally. | Spec; input reader needs key release/hold; JS focus model needed. |
| FR-IN-03 | P0 | Wheel scrolls active pane; on Settings/overlays moves focus; adjusts focused sliders/cycle values; respects reduced motion. | Partial Now (scroll only); Spec for focus/value. |
| FR-IN-04 | P0 | Back closes top overlay/sub-page first, then goes Home, then ends call; long Back returns Home without ending call. | Partial Now; Spec for overlay stack and long press. |
| FR-IN-05 | P0 | Mute short toggles latch; Mute hold is momentary mute during a call; long hold opens Sound panel. | Partial Now; release/hold Spec. |
| FR-IN-06 | P0 | Touch and physical input have parity for all actions; touch sets focus. | Partial Now; Spec for gestures/focus. |
| FR-IN-07 | P0 | Visible focus ring, keyboard/Playwright focus paths, disabled controls explain why. | Spec. |
| FR-IN-08 | P1 | Touch horizontal swipe switches tabs; top-edge swipe opens Quick Settings; bottom swipe closes dismissible sheets. | Spec; Validate touch panel. |
| FR-IN-09 | P1 | Input device hot-plug detection and status in Settings/Diagnostics; missing devices show warnings without freezing UI. | Now (evdev rescan, snapshot); enhance copy/UI. |
| FR-IN-10 | P1 | Simulator mirrors press/release/long/hold/wheel/focus and all overlay flows. | Partial Now; extend. |
| FR-IN-11 | P2 | User-remappable buttons, double-press macros, USB keyboard shortcuts. | Future. |

### 8.2 Conversation, captions, and transcript

| ID | Priority | Requirement | Status / gap |
| --- | --- | --- | --- |
| FR-VC-01 | P0 | Start call only after preflight: not active, no Muse pairing busy, no Bluetooth connect busy, valid Muse pairing. | Now (unpaired, pairing, Bluetooth busy checks); keep all errors visible. |
| FR-VC-02 | P0 | Call phases idle/starting/listening/thinking/speaking drive orb, pill, caption, timer, and Hero copy consistently on every screen. | Now. |
| FR-VC-03 | P0 | Live Muse caption on Home and Face, full transcript in Chat, partial/interrupted/final tags, system entries for start/end/reason. | Now. |
| FR-VC-04 | P0 | Mute zeroes mic frames immediately and shows Muted copy/orb/chip/toast; mute persists. | Now. |
| FR-VC-05 | P0 | End paths: Dial short/long, Back short, Talk button, orb tap, API; end reasons user/idle/overall/remote/error/shutdown shown in Chat. | Now (some input additions Spec). |
| FR-VC-06 | P1 | Chat auto-follow, Jump to live, copy/save/clear transcript actions, retention setting. | Spec. |
| FR-VC-07 | P1 | Replay last reply action when speaker active; disabled reason otherwise. | Spec; needs SDK replay or local buffered PCM policy. |
| FR-VC-08 | P1 | Caption size/contrast/keep-on-Face settings. | Spec. |
| FR-VC-09 | P1 | Input test screen: 4-channel levels, dBFS, mute, mic health. | Spec. |
| FR-VC-10 | P2 | Wake word, follow-up mode, continuous conversation, dictation, notes, reminders, translations. | Wake word opt-in implemented (off by default); follow-up and the other items are Future (Round 2). |

### 8.3 Audio routing, Bluetooth, and USB audio

| ID | Priority | Requirement | Status / gap |
| --- | --- | --- | --- |
| FR-AU-01 | P0 | No internal speaker; captions always produced; no speaker never blocks a call. | Now. |
| FR-AU-02 | P0 | Auto route: connected Bluetooth speaker → non-card-0 USB/ALSA → card 0 → captions; disconnected Bluetooth skipped. | Now. |
| FR-AU-03 | P0 | Bluetooth A2DP source via BlueALSA; PCM `bluealsa:DEV=MAC,PROFILE=a2dp`; player via `aplay`. | Now (host syntax/fake backend only); Validate hardware. |
| FR-AU-04 | P0 | Bluetooth scan, pair, trust, connect, disconnect, busy guards, pause during Muse pairing/call, list states and errors. | Partial Now: scan stop, forget confirmation UI, alias display and API rename, last-speaker auto-reconnect, phone-audio hint; Validate real BlueZ. |
| FR-AU-05 | P0 | Selected Bluetooth offline uses NullOutput immediately; mid-reply failure degrades to captions with warning and keeps call. | Now. |
| FR-AU-06 | P1 | Volume 0–100% per output, test speaker chime, quiet/Sound panel, sound cues optional. | Partial Now: per-type volume (Bluetooth/USB), 1-second test chime, captions-only result; Sound panel cues remain Spec; Validate real audio. |
| FR-AU-07 | P1 | Forgetting/renaming speaker, auto-reconnect last speaker, fallback explanation in UI. | Partial Now: disconnect/offline UI, forget with confirm, boot auto-reconnect, alias save/display/API rename; rename text entry Spec; Validate. |
| FR-AU-08 | P1 | USB DAC detection/selection, role switch guidance, safe reboot flow. | Partial Now (auto detect, docs); Spec UI role switch; Validate. |
| FR-AU-09 | P2 | A2DP sink/bridge, multi-speaker, equalizer, soundscapes, playback from local/stream source. | Future; Validate value/radio limits. |

### 8.4 Muse setup, network, and system visibility

| ID | Priority | Requirement | Status / gap |
| --- | --- | --- | --- |
| FR-CN-01 | P0 | Muse pairing UI: BLE name, countdown, Pair/Pair again, Refresh, token hint, steps, error and success notes. | Now; add cancel, re-pair confirm, troubleshooting sheet. |
| FR-CN-02 | P0 | SDK token stored 0600, never shown in UI/API/logs; missing/invalid states explained. | Now. |
| FR-CN-03 | P0 | Network chip/card show interface/IP/online; offline does not crash; Muse calls report clear errors. | Now; add Network & USB detail page and re-check action. |
| FR-CN-04 | P0 | USB mode tradeoff visible in UI/docs; device mode network and host mode DAC/network explained; no destructive switch without confirm. | Partial Now (docs); Spec UI; Validate BSP helper. |
| FR-CN-05 | P0 | Diagnostics shows all service, input, Bluetooth, audio, network, system facts; failures include next step. | Partial Now: Diagnostics overlay + `musething-doctor` command; Validate on device. |
| FR-CN-06 | P1 | Updates screen with real OTA state or honest “not configured”; install/reboot/rollback flow. | Spec; Validate SWUpdate integration. |
| FR-CN-07 | P1 | Display brightness/night mode/ambient timeout with real backlight path or software fallback. | Spec; Validate backlight. |
| FR-CN-08 | P1 | Reset settings vs full reset, restart daemon, reboot/power off confirmed. | Spec; Validate permissions/BSP commands. |
| FR-CN-09 | P2 | Companion web/phone UI, USB storage export, Wi-Fi dongle support, OTA auto-check. | Future. |

### 8.5 UI, settings, accessibility, and privacy

| ID | Priority | Requirement | Status / gap |
| --- | --- | --- | --- |
| FR-UI-01 | P0 | Every visible element in Sections 4–6 has a function, status meaning, or accessible label. No dead card/icon/animation. | Partial Now; traceability matrix in Section 12 audits this. |
| FR-UI-02 | P0 | 800×480 layout without horizontal scroll; focus kept in view; text doesn’t clip key values; long names truncate with full value available. | Partial Now; Spec focus/long-name handling. |
| FR-UI-03 | P0 | Touch targets and contrast meet accessibility targets; color paired with text/shape; captions always readable. | Partial Now; audit/validate with screenshots and contrast checks. |
| FR-UI-04 | P0 | Reduced motion honors system and in-app setting; no state relies on animation alone. | Now (CSS prefers-reduced-motion); Spec in-app toggle. |
| FR-UI-05 | P1 | On-device Control Legend covers every input and icon. | Partial Now: three-tab legend in simulator; hardware validation pending. |
| FR-UI-06 | P1 | Settings persist atomically (0600), validate every value, normalize Bluetooth ids, and show in API state. | Now for current settings; Spec for new keys. |
| FR-UI-07 | P1 | Privacy: transcript clear/retention, no secrets in logs/API/UI, local-only default bind, Bluetooth Just Works warning. | Partial Now; Spec retention/export controls. |
| FR-UI-08 | P1 | Screen reader semantics: landmarks, labels, live regions, focus order; test with Chromium accessibility tree. | Partial Now; Spec audit. |
| FR-UI-09 | P2 | Themes, localization/RTL, custom icon packs, large text beyond captions, sound-cue personalization. | Future. |

### 8.6 Documentation and API completeness

| ID | Priority | Requirement | Status / gap |
| --- | --- | --- | --- |
| FR-DOC-01 | P0 | README covers features, controls, setup, Bluetooth/USB audio, network, build, API, tests, limits. | Now; update continuously with features. |
| FR-DOC-02 | P0 | On-device Help/Control Legend mirrors README control table and error steps. | Partial Now: controls/legend/setup copy synced; expand error steps. |
| FR-DOC-03 | P0 | API endpoints/actions/settings/state fields documented and covered by server tests. | Now; extend for new actions/settings. |
| FR-DOC-04 | P0 | Hardware validation checklist and first-build checklist kept current. | Now; extend for every new hardware path. |
| FR-DOC-05 | P1 | Troubleshooting matrix: symptom → cause → UI message → fix → where to look. | Partial Now; expand. |
| FR-DOC-06 | P1 | Release notes and setup quick-start card (one page) for each image. | Spec. |

---

## 9. Non-functional requirements

### 9.1 Performance and resource limits

- UI state updates under SSE must stay smooth on S905D2; no animation or DOM
  rebuild on every meter frame except targeted text/width updates.
- Transcript list updates only when its signature changes (current pattern), and
  Bluetooth rows only when device signature changes.
- Meter/mic frames never block the asyncio loop; audio stays in worker threads
  (`aplay` writer, Bluetooth worker, mic capture).
- Memory budget: stay within the existing Chromium + Weston + Python footprint;
  cap transcript memory (e.g., 500 entries in memory, 100 persisted) and log
  viewer lines (e.g., 200). Avoid loading images/audio blobs into Python memory.
- Boot/usability target: faceplate answers `/api/health` and first state within
  existing kiosk wait; setup and settings interactions respond under 150 ms.
- Bluetooth scan stays bounded (~8 s), connect has timeout and busy guard;
  network probe timeout ~1.2 s and interval 8 s.

### 9.2 Reliability and degradation

- Every subsystem failure is represented in state (`error`/`problem`/`error_code`)
  and shown in at least one visible place, with a next action.
- Daemon crash/restart: Chromium reconnect banner, no white screen; settings
  and pairing persist; active call ends cleanly.
- Output failure never ends a call; mic failure ends call with clear message;
  Bluetooth loss falls back to captions; network loss before call shows error.
- Input device removal/reconnect does not freeze the loop; UI reports missing
  controls in Settings/Diagnostics.
- Atomic settings writes (temp file + replace, 0600); state directory 0700.

### 9.3 Security and privacy

- Kiosk/web server binds `127.0.0.1` on device (current); simulator optionally
  binds `0.0.0.0` only for preview and is clearly marked Simulator.
- No token, access token, refresh token, or pairing secret in state, logs,
  diagnostics summary, screenshots, or error strings.
- Transcripts and diagnostics export are explicit user actions; Clear
  transcript clears persistent copy. Diagnostics copy redacts identifiers only
  when they are secret, not node id required for support unless user opts out.
- Bluetooth pairing uses Just Works for headless speakers; UI warns when
  pairing a new device and never silently trusts unknown devices. Forget removes
  trust/pairing. Muse BLE pairing warning from docs stays visible in Help.
- USB host role exposes device to connected USB devices; UI explains powered
  hub requirement and host-mode risks before switching.
- Future companion API/network access requires explicit auth token and TLS or
  USB-only binding; not enabled by default.

### 9.4 Accessibility

- Captions are always available and never hidden by audio-only behavior.
- Physical controls work without touch; touch works without physical controls;
  focus ring and activation cover Settings/overlays.
- Text sizes: body >= 11 px, captions 14 px default with Large option, clock
  digits large; high-contrast palette; status always has text/shape.
- Reduced motion stops continuous loops; no rapid flashing; animations under
  3 Hz and no full-screen strobing.
- Error copy uses short common words, active voice, and tells the next step;
  avoid error codes alone (show both short text and optional code in Diagnostics).

### 9.5 Maintainability and testability

- Hardware access isolated behind backends (BlueZ backend, ALSA/aplay, evdev,
  sysfs); host tests use fakes as today.
- Input grammar, settings validation, routing priority, and state transitions
  are pure or unit-testable; UI logic has Playwright/JS checks.
- Every new UI element has an id/class, state source, action handler, and test.
- No new third-party runtime dependency without checking the pinned Yocto
  layers and image size.

---

## 10. State, API, settings, and architecture plan

### 10.1 Existing contracts to preserve

- `GET /api/health` → `{ok, service, version, mode}`.
- `GET /api/state` snapshot keys: `service`, `version`, `mode`, `sim`, `now`,
  `uptime_s`, `tab`, `call`, `muse`, `pairing`, `bluetooth`, `audio` (`mic`,
  `output`, `muted`), `input`, `network`, `system`, `settings`, `choices`,
  `transcript`, `last_reply`, `caption`.
- `GET /api/events` SSE messages: `state`, `meter`, `toast`, `input`.
- `POST /api/action`: existing actions plus `scan_bluetooth`,
  `connect_bluetooth {mac}`, `refresh`, `start_pairing {force}`, `set_setting`,
  `set_tab`, call/mute actions.
- `POST /api/input` simulator-only: key preset/select/back/mute and wheel.
- Settings keys now: `mic_gain_db`, `mic_threshold`, `idle_timeout_s`,
  `overall_timeout_s`, `output_device`, `mic_muted`, `wake_word_enabled`,
  `wake_sensitivity`; choices exposed in state. The daemon listens locally for
  “Hey Muse” while idle when `wake_word_enabled` is true, using the SDK's
  `WakeWordDetector` and `WakeWordInput`. A wake opens a call with pre-roll;
  `speech_timeout=5` ends a call with no speech as `no_speech`, and the normal
  `idle_timeout_s` ends a call after speech goes quiet.

### 10.2 Proposed state additions

| Area | Proposed fields | Purpose |
| --- | --- | --- |
| `input.focus` | `{id, kind, index}` or null | Visible wheel/centre focus; UI action `focus` changes it; input selects it. |
| `input.long_press` | event capability / last gesture | Debug and simulator parity for long/hold. |
| `ui.overlay` | `{kind, id}` or null | Current sheet/modal/wizard/ambient state for Back/Preset routing. |
| `ui.focus` | same as input focus or separate view focus | Deep-link and restore focus after modal close. |
| `audio.output.volume` | `0.0–1.0`, changed by Quick Settings | Persist per output route. |
| `audio.output.test` | `{state, message}` | Last speaker test result. |
| `display` | `{brightness, night_mode, ambient, timeout_s, backlight_available}` | Display control and fallback. |
| `bluetooth.devices[]` | add `forgetting`/`discovering` state; `output.selected` already exists | Forget/cancel and clearer row states. |
| `network.usb_role` | `device` / `host` / `unknown`, pending switch | Explain port state before role switch. |
| `diagnostics` | bounded check list `{id, ok, detail, action}` | Diagnostics screen and health summary. |
| `transcript_meta` | `{count, persisted, clearable}` | Chat actions and privacy state. |
| `onboarding` | `{complete, step, skipped_steps}` | Setup wizard resumption. |
| `update` | `{available, version, state, progress, error}` | Update screen; null/unavailable if OTA not configured. |
| `power` | `{restart_pending, reboot_required}` | Confirmed system actions. |

### 10.3 Proposed API actions and settings

| Proposed action | Payload | Guards / result |
| --- | --- | --- |
| `focus` | `{id}` | Valid visible focusable control; no-op if hidden. |
| `activate` | `{id}` | Activate a named control; used by Dial/simulator. |
| `set_overlay` | `{kind, id?, open}` | Open/close sheet/modal/wizard; Back stack obeys this. |
| `back` | `{long?: bool}` | Apply exact Back grammar; returns `{handled, action}`. |
| `dial` | `{long?: bool}` | Global Dial grammar; avoids duplicating focus rules in JS. |
| `wheel` | `{delta, id?}` | Scroll/focus/value adjustment; valid delta clamp. |
| `cancel_scan` | none | Stop Bluetooth discovery and return list. |
| `forget_bluetooth` | `{mac}` | Confirm in UI; untrust/remove device; clear output if selected. |
| `test_speaker` | none | Short chime on active output; captions-only message otherwise. |
| `set_volume` | `{value}` | 0–1 or 0–100 normalized; persisted per output. |
| `set_brightness` | `{value}` | 0–1; backlight sysfs or software dim fallback. |
| `set_usb_role` | `{role: "host" or "device"}` | Confirm modal; runs BSP helper; returns reboot required. |
| `restart_daemon` / `reboot` / `power_off` | none | Confirm modal; blocked during update/install. |
| `run_diagnostics` | none | Refresh diagnostics checks. |
| `clear_transcript` | none | Clear memory + persisted history. |
| `set_onboarding` | `{step, complete}` | Persist setup wizard progress. |
| `check_update` / `install_update` | none | Only when OTA backend exists. |

New settings keys (all validated, atomic, 0600): `volume`, `brightness`,
`night_mode`, `ambient_timeout_s`, `captions_size`, `captions_keep`, `motion`,
`sound_cues`, `onboarding_complete`, `transcript_retention`, `auto_reconnect`,
`muse_auto_refresh`. Existing settings keep their current names and values.

### 10.4 Input and daemon architecture changes

1. **Input reader:** emit down/up events with timestamps and wheel steps;
   daemon handler computes short/long/hold timers and dispatches semantic events.
   Keep press-only compatibility for existing tests; add new tests for hold/release.
2. **Focus manager:** UI owns DOM focus and focus ring; sends `focus` to daemon
   or computes in JS with `aria-activedescendant`/real focusable elements. Daemon
   returns `input` SSE events for wheel as today; JS applies them to active screen.
3. **Overlay/back stack:** one stack in JS and mirrored in state (`ui.overlay`,
   `ui.stack`) so physical Back and SSE re-render stay consistent.
4. **Audio volume:** add software gain stage before the output queue or per-output
   BlueALSA/ALSA mixer where available; keep `ResilientOutput` semantics; mute
   separate from mic mute. Output volume never delays captions.
5. **Display:** probe `/sys/class/backlight` (or BSP brightness path); if present
   set brightness via sysfs with safe min; else CSS overlay dim with clear
   `backlight_available: false`.
6. **System controls:** wrap `superbird-usb-role`, `systemctl`, reboot/poweroff
   behind daemon methods with allowlists, timeouts, confirm state, and clear
   errors; never shell-interpolate user input.
7. **Diagnostics:** collect bounded read-only checks in a worker; redact secret
   values; expose summary copy text; no arbitrary shell endpoint.
8. **Persistence:** add settings fields with defaults/migration; keep unknown or
   old settings ignored safely; keep state files root-only (0600/0700).
9. **Simulator:** mirror new actions/state and allow scripted scenarios for
   onboarding, Bluetooth, offline, errors, focus, and long press.

### 10.5 Screen/state diagram (target)

```text
Boot splash
   │ first state
   ▼
[Home] ⇄ [Chat] ⇄ [Face] ⇄ [Settings]   (Presets 1–4 / rail / swipe)
   │
   ├─ tap Dial / Talk → call state machine
   │      idle → starting → listening ↔ thinking ↔ speaking → idle
   │      (mute, captions, timer, output route stay visible)
   ├─ Presets long → Quick Actions / Chat actions / Ambient / Quick Settings
   ├─ chips / cards → Pairing / Output picker / Audio / Network / Diagnostics
   └─ Settings cards → sub-pages / modals / wizards
Overlay stack: base tab → sheet/sub-page → modal/confirm → toast
Back: pop overlay → base tab → Home; long Back: Home always
```

---

## 11. Testing, accessibility, and documentation plan

### 11.1 Test layers

1. **Pure unit tests:** input event decoding (down/up/hold/wheel), focus order
   helpers, settings validation/migration, output route priority, volume math,
   caption/transcript retention, diagnostics formatting, back-stack logic.
2. **Fake-backend integration:** Bluetooth controller scan/pair/connect/cancel/
   forget/timeout/unavailable; audio fallback; network probe; USB role helper
   command construction; display brightness fallback; service actions with
   mocked subprocess/systemd.
3. **HTTP/SSE server tests:** every action validates payloads, rejects bad values
   with 400, respects guards (call/pairing/Bluetooth busy), state contains new
   fields, SSE emits state/meter/input/toast, simulator-only input stays 403 on
   device mode.
4. **Browser UI checks:** Playwright at 800×480 for each screen and overlay,
   touch/physical parity, focus ring with wheel/Dial, long-press/hold paths,
   reduced motion, offline/error states, Bluetooth rows, pairing wizard,
   screenshots refreshed when UI changes.
5. **Simulator scenarios:** offline network, missing token, pairing open/expired,
   Bluetooth unavailable/scanning/connecting/offline, USB DAC present/missing,
   call phases, output failure, setup wizard, diagnostics failures.
6. **Hardware validation (required before claiming feature works):** panel
   brightness/touch, evdev key down/up/repeat, wheel detents, long press timing,
   four-mic input, USB device/host modes, USB DAC, Bluetooth BLE + A2DP pairing
   in both orders, BlueALSA playback, volume, power cycle persistence, OTA if
   implemented.
7. **Host checks each change:** `python3 -m compileall -q musething tests`,
   `node --check web/app.js`, `python3 -m unittest discover -s tests`; SDK
   contract tests when `musegadget` is installed. Keep skip counts honest.

### 11.2 End-to-end acceptance test matrix

| Test | Steps | Pass condition |
| --- | --- | --- |
| Fresh setup | Wizard from boot through pairing, speaker, tour | Home shows linked, route, ready; no token in UI/state |
| Call lifecycle | Start, speak, mute/unmute, end by Dial, Back, touch, long Dial | Captions, timer, phase, transcript, end reason all correct |
| Call from overlay | Open Quick Settings, start call by long Dial, close overlay | Call starts; overlay closes; controls remain usable |
| Captions-only | No speaker selected; run call | Call succeeds; Face/Home captions stream; output card explains captions |
| Bluetooth speaker | Scan, pair, use, speak, turn speaker off mid-reply, reconnect | Audio on speaker, captions always; offline warning; fallback; reconnect works |
| Bluetooth guards | Scan/connect during call, open Muse pairing during scan, start call during connect | Each blocked with plain reason and no state corruption |
| Muse pairing | Open window, finish in app, timeout, re-pair, missing token | Countdown/status accurate; errors actionable; no dead buttons |
| USB DAC | Host mode, select DAC, test, call, unplug mid-reply, return device mode | Audio on DAC; fallback warning; network/SSH returns after revert |
| Network offline | Remove network; start call; restore network | Clear offline chip/card/error; recovery works without restart |
| Settings | Change every setting via touch, wheel, and API; invalid values | Persist, normalize, apply, reject invalid, survive restart |
| Reset/power | Confirm cancel and confirm actions | Cancel safe; action works; expected state cleared; UI reconnects |
| Accessibility | Reduced motion, keyboard-only simulator, touch-only simulator, screen reader tree | All flows reachable; focus visible; no color-only status |
| Docs sync | Compare Control Legend, README control table, UI labels, tests | No stale “comes later”/dead control references |

### 11.3 Documentation deliverables

| Document | Audience | Required content |
| --- | --- | --- |
| README quick start | New owner | Hardware requirements, flash, power/network, token, pairing, controls, speaker routes, API, tests, limits |
| On-device Control Legend | Every user | Every button short/long/hold, wheel/focus, touch gestures, icons, tones, recovery |
| Setup guide card | New user | Steps 1–6 from Section 5.4, SSH token command, network help, pairing fallback |
| Bluetooth & speaker guide | User with speaker questions | A2DP source, BlueALSA, scan/pair/connect/use/forget, fallback, USB DAC, `bluetoothctl` fallback, verify commands |
| Network & USB guide | User changing USB role | Device vs host tradeoff, powered hub, internet sharing, USB Ethernet, revert steps |
| Troubleshooting matrix | Support/user | Symptom → visible message → next step → diagnostic location |
| Diagnostics reference | Support | All checks, error codes, redaction/export behavior |
| Privacy & security note | User | Token storage, local API, transcripts, Bluetooth pairing warning, reset levels, OTA verification |
| Developer/API reference | Maintainer | State schema, actions, settings, SSE events, input model, simulator controls, test commands |
| Release notes | User | New features, changed controls, fixes, known limits, hardware validation status |

---

## 12. Phased delivery, risks, and traceability

### 12.1 Delivery phases

| Phase | Scope | Exit criteria |
| --- | --- | --- |
| **P0 — Complete current surfaces** | Input down/up/hold, long-press matrix, focus ring for Settings/overlays, Dial select + global long press, Back stack, Quick Settings, Output picker, Control Legend, speaker test, volume, forget/cancel scan, Setup wizard skeleton, chip/card tap actions, theme/motion polish | Every physical input and every existing visible element has a documented working action; simulator/Playwright cover all screens; hardware checklist starts |
| **P1 — Complete device utility** | Display brightness/night/ambient timeout, Input test, Network & USB role switch with confirms, Diagnostics, Updates (if OTA available), Reset & Power, persistent transcript controls, onboarding tour, accessibility audit, full docs | Setup to daily use and recovery work without SSH except token/initial network; all new actions server-tested; hardware validation results recorded |
| **P2 — Muse charm expansion** | Round 2 selected ideas: ambient faces/themes, timers/reminders, companion web/phone helper, OTA auto-check, sound cues/soundscapes where speaker exists, developer/plugin hooks, localization | Prioritized Round 2 shortlist passes value/effort/risk review; only hardware-validated items ship |

### 12.2 Risks and open hardware questions

| Risk / question | Impact | Mitigation / validation |
| --- | --- | --- |
| BLE Muse pairing and A2DP audio share one radio and are unverified on hardware | Core audio or pairing may conflict | Validate both orders early; show coexistence state/limits; fallback pairing path; captions always work |
| Real BlueZ D-Bus backend and BlueALSA playback untested here | Bluetooth feature may fail on image | Run device checklist; capture D-Bus errors; keep fake-backend tests; add `bluetoothctl` fallback docs |
| Current input reader ignores key releases/repeats | Long press/hold grammar cannot work | Implement down/up event model first in P0; Validate physical repeat timing |
| Backlight path/touch multi-touch unknown | Brightness/gesture promises could be empty | Probe sysfs; software dim fallback; mark gestures Validate; never ship dead controls |
| USB role switch via BSP helper and reboot behavior | Network could drop unexpectedly | Confirm modal with exact tradeoff; allowlist command wrapper; test revert path; keep docs |
| 512 MB RAM/516 MiB rootfs | New UI/logs/updates may exceed limits | Bound transcript/log memory; no heavy dependencies; measure build and runtime; image size check |
| No battery/LED/light sensor/haptics confirmed | Feature ideas may be impossible | Do not design core experience around them; list only as Validate/Future |
| Just Works Bluetooth pairing has no MITM protection | Security risk in shared spaces | Warn in Help/Bluetooth card; trust only chosen devices; forget clears trust; document |
| OTA/SWUpdate service state unknown | Updates card could be fake | Show honest unavailable state unless OTA backend exists; never claim update check without it |
| Wake word accuracy on Car Thing microphones is unverified | False wakes or missed wakes | Keep wake word opt-in and off by default; expose low/default/high sensitivity and 5 s no-speech stop; validate on device |

### 12.3 Traceability matrix — every current element and control

Legend: **Keep** = already implemented and in spec; **Enhance** = existing element
gets additional target behavior; **New** = target addition; **Validate** = needs
hardware/real service test.

| Area / current ID or element | Current behavior | Target spec | Status |
| --- | --- | --- | --- |
| `chip-muse` / `chip-muse-text` | Muse state chip | Tap opens Muse pairing; long press pairing detail; Pairing… tone accent | Enhance |
| `chip-net` / `chip-net-text` | Network state chip | Tap opens Network & USB detail; online/USB/offline states | Enhance |
| `chip-mic` / `chip-mic-text` | Mic state chip | Tap opens Audio settings/Input test; live/muted/error states | Enhance |
| `chip-out` / `chip-out-text` | Output state chip | Tap opens Output picker; Bluetooth/BT offline/Captions/Speaker states | Enhance |
| `clock` | 24h clock | Tap Ambient; long press Display & Sound | Enhance |
| `.brand-mark`, `.brand-name` | Brand | Tap About; mark reflects phase tone | Enhance |
| `.rail-btn` Home/Chat/Face/Settings + key labels | Tab switching | Preset short/long + rail; active mint bar; badge dots; focus | Enhance |
| `.rail-foot` dial icon + text | Static hint | Tap Control Legend; updates with active hints | Enhance |
| `boot`, `boot-orb`, `boot-text` | Boot splash | Adds failure/recovery state and retry | Enhance |
| `reconnect` | SSE reconnect banner | Attempt count and retry; never white screen | Enhance |
| `toast` | Transient info/warn/error | Tap dismiss; screen-reader live region; bounded copy | Keep |
| Home `.orb-wrap` / `.face` | Phase face | Tap call toggle, long press Help, focusable | Enhance |
| `hero-eyebrow`, `hero-state`, `hero-sub`, `hero-caption`, `hero-error` | Hero copy/caption/error | State matrix, tap caption to Chat, error next step, reduced motion | Keep/Enhance |
| `talk-btn`, `talk-btn-text` | Start/End/Cancel call | Primary focus control; large touch target; state tones | Keep |
| `now-pill`, `now-timer`, `now-note` | Conversation card | Tap call detail; reason/elapsed copy; focusable | Enhance |
| `dash-muse-pill/main/sub` | Muse card | Tap pairing; long press refresh; token status copy | Enhance |
| `dash-mic-pill/main/db` + meter | Mic card | Tap Audio; long press Input test; dBFS text | Enhance |
| `dash-out-pill/main/sub` | Speaker card | Tap Output picker; long press test speaker; offline fallback copy | Enhance |
| `dash-sys-pill/temp/mem/net` | System card | Tap Diagnostics; thresholds/warnings | Enhance |
| `dash-last-pill/reply` | Last reply card | Tap Chat; live/final/interrupted; replay option (P1) | Enhance |
| Chat `.orb-wrap.small`, `chat-side-state`, `chat-side-sub`, meter | Side status | Same phase/tone/meter; visual mirror of call state, not a second call control | Keep |
| `chat-talk-text` | Chat Talk button | Start/End call; focusable | Keep |
| `chat-pill` | Chat phase pill | Same tone grammar | Keep |
| `chat-empty`, `chat-empty-sub`, empty art | Empty transcript | Contextual copy; hidden once entries exist | Keep |
| `transcript`, `transcript-list`, `.msg`/`.msg-system` | Messages and dividers | Streaming, partial caret, interrupted tag, user/Muse/system roles, auto-follow, Jump to live | Enhance |
| Chat actions (none now) | — | Preset 2 long: jump live / copy/clear/save transcript | New |
| Face `.orb-wrap.giant`, rings, `.face` | Phase animation | Tap call, long press Ambient, reduced motion, focus | Enhance |
| `face-caption`, `face-caption-tag`, `avatar-caption` | Live caption | Tap opens Chat; size option; error/interrupted tags | Enhance |
| `face-clock`, `face-date` | Big clock/date | Tap Ambient; long press Display & Sound | Enhance |
| `face-phase-text`, `.phase-dot` | Phase label/dot | Same tone/text grammar | Keep |
| `face-muse`, `face-mic`, `face-out`, `face-net` | Facts grid | Each opens its settings/detail; offline captions state | Enhance |
| `.face-hints` | Dial/Wheel/M hints | Dynamic physical hints + tap Control Legend | Enhance |
| Settings header pill `settings-mode-pill` | Simulator/On device | Keep; tap About/Diagnostics | Keep |
| Pairing `set-pair-pill/desc/pair-window/pair-ble-name/pair-countdown/set-pair-note` | Pairing state, window, note | Cancel window, re-pair confirm, countdown warn tone, troubleshooting link | Enhance |
| `pair-btn`, `pair-btn-text`, `pair-refresh-btn` | Pair/refresh | Disabled reasons visible; confirm re-pair; focusable | Enhance |
| `pair-steps`, `token-hint` | Onboarding steps/token help | Long press exact command; hide when ready; setup wizard link | Enhance |
| Audio `set-audio-pill`, `set-mute-sub`, `set-mute-btn` | Mute toggle + state | Physical M sync, aria-pressed, hold hint, focus | Enhance |
| `set-gain-btn`, `set-gate-btn` | Cycle gain/gate | Wheel change while focused, helper copy, preview dBFS | Enhance |
| `set-out-sub`, `set-out-btn` | Cycle speaker | Full Output picker on hold/tap; offline fallback copy; test/volume | Partial Now: picker button, volume, test, offline copy; hold shortcut Validate |
| Audio `.setting-note` | Captions/USB/BT explanation | Dynamic route explanation + fallback note | Enhance |
| New Audio rows | — | Volume slider, Test speaker, Input test | Partial Now: stepped volume and Test speaker; Input test Spec |
| Conversation `set-timeout-pill`, `set-idle-btn`, Mute row, note | Idle timeout cycle/mute hint | Overall limit, captions settings, hold hint | Enhance |
| Bluetooth `bt-card`, `set-bt-pill`, `set-bt-desc`, `bt-scan-btn`, `bt-scan-text` | Scan/state | Cancel scan, busy reasons, focusable, real list state | Enhance |
| `set-bt-note`, `bt-list`, `bt-device-*`, `bt-use-btn` | Result/rows/actions | Forget/rename/test/disconnect menu, connected/offline/connecting rows, disabled reasons | Partial Now: disconnect and selected-row test; forget/rename Spec |
| `set-bt-empty`, `set-bt-help` | Empty/help copy | Simulator/empty distinctions, coexistence warning, hub advice | Keep/Enhance |
| Controls `.controls-grid`, `set-input-note` | Six control rows/note | Long-press variants, center focus explanation, tap row opens legend | Enhance |
| Hardware `set-hw-pill`, `set-mic-device`, `set-net`, `set-node`, `set-inputs`, `set-version` | Hardware facts | Tap/long press details, storage/temp/SDK/Bluetooth rows, warnings | Enhance |
| New Settings cards | — | Display & Sound, Network & USB, Diagnostics, Updates, About & Help, Reset & Power | New |
| API `/api/health`, `/api/state`, `/api/events`, `/api/action`, `/api/input` | Existing endpoints/actions | New actions/fields from Section 10; backward compatible; validation/tests | Enhance |
| Physical Presets 1–4, Dial/Enter, Back/Esc, Mute/M, Wheel | Press/wheel only | Full short/long/hold/focus grammar (Section 3) | Enhance |
| Touch | Tap controls/scroll | Tap + swipe tabs + edge Quick Settings + long press help, parity with physical | Enhance |
| Icons/animations (Section 6) | Existing SVG/keyframes | Every icon/animation mapped to state/action; reduced motion; no dead decoration | Keep/Enhance |

### 12.4 Definition of done for the complete Muse Thing

A release is complete when:

1. The acceptance matrix in Section 11.2 passes in simulator and the hardware
   checklist has recorded results for every hardware-dependent row.
2. Every row in Section 12.3 is either implemented or explicitly deferred in the
   roadmap with a user-visible reason (no silent dead controls).
3. Every button and wheel action in Section 3.3 works and matches the on-device
   Control Legend and README.
4. Every screen and overlay has empty, loading, active, offline, error, and
   simulated states, and all are reachable in tests.
5. Snapshots/screenshots and docs match the shipped UI; no stale “comes later”
   copy remains.
6. Host tests, JS syntax check, and compile check pass; new behavior has tests;
   hardware/Yocto limits are stated honestly in release notes.

See [Round 2 charm and gadget brainstorm](muse-thing-charm-brainstorm.md) for the
second-pass expansion backlog.

