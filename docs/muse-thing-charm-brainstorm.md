# Muse Thing / Muse Charm — Round 2 Opportunity Brainstorm

**Status:** Blue-sky product backlog (Round 2). Nothing here is a commitment until
it passes hardware validation, value/effort review, and the Round 1 complete
experience in [muse-thing-experience-spec.md](muse-thing-experience-spec.md).

**Date:** 2026-12-31

## How to read this document

Round 1 asked: “How do we use every button, the wheel, the center press, the
screen, the microphones, the speaker path, and the USB/Bluetooth ports so the
converted Car Thing feels complete and nothing is wasted?”

Round 2 asks a bigger question: “Once Muse Thing is complete, what else would a
person actually want from a Muse gadget or Muse charm in daily life?”

**Grounded constraints (do not pretend these do not exist):**

- Car Thing has **no built-in speaker**, **no Wi-Fi**, **no confirmed battery,
  ambient light sensor, LED, or haptic motor**, one **shared USB-C port**, a
  **512 MB RAM** / 4 GB eMMC budget, an 800×480 touch screen, four PDM mics,
  seven buttons plus a rotary wheel, and one Bluetooth radio shared by BLE Muse
  pairing and classic A2DP audio.
- It is powered by USB-C, so treat it as a **desk / kitchen / car-mounted USB
  companion** unless a battery is proven.
- Captions work without any speaker. Any idea that depends on sound must still
  leave a visible, calm fallback.
- Muse cloud features depend on what the Muse Gadget SDK actually exposes. If an
  idea needs a new SDK capability, mark it as a discovery item, not a promise.

**Scoring tags:** `VH` very high user value, `H` high, `M` medium; `E` effort:
`S` small, `M` medium, `L` large; `HW` needs hardware validation; `SDK` needs
Muse SDK capability; `NET` needs network/cloud; `SEC` has privacy/security work.

---

## 1. Voice, conversation, and Muse intelligence

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 1 | **Wake word with clear mute privacy** | Truly hands-free calls at a desk or in a car | VH / L / SDK + HW. Must show unmistakable listening state and hardware/software mute. |
| 2 | **Push-to-talk modes** | Some users prefer press-and-hold instead of tap-to-toggle | H / S. Center hold or Mute hold starts/stops listening without wake word. |
| 3 | **Conversation mode (continuous follow-up)** | Ask follow-up questions without pressing the dial again | H / M / SDK. Distinct “Follow-up” pill and a visible way to stop. |
| 4 | **Barge-in / interrupt Muse while speaking** | Users change their mind mid-answer | H / M / SDK + HW. Must handle echo risk on half-duplex audio. |
| 5 | **Replay last reply** | Missed a sentence while a car or kitchen noise happened | VH / M / SDK. Buffer last response locally if SDK has no replay call. |
| 6 | **Skip / next / stop reply control** | Long answers need quick controls | H / M / SDK. Wheel or tap controls while speaking; captions remain. |
| 7 | **Voice profiles / preferred voice style** | Different voices for different users, moods, or languages | M / SDK. Show profile in Settings; never store voiceprints without consent. |
| 8 | **Multi-language replies and live translation** | Travel, bilingual homes, language learning | H / M / SDK + NET. Show source/target language in Chat. |
| 9 | **Dictation to notes** | Turn Muse Thing into a quick voice notepad | VH / M / SDK. Save text locally, view in Chat/Notes, export via file or companion. |
| 10 | **Reminders and quick timers by voice** | The most useful desk-charm function after calls | VH / M / local + NET. Ring with sound if speaker exists; always show full-screen caption and flash-free notice. |
| 11 | **Meeting / interview notes mode** | Capture decisions or questions hands-free | M / L / SEC + SDK. Explicit recording indicator, retention controls, delete. |
| 12 | **Conversation history search** | Find what was said last week | H / M. Local search on Chat; keyboard via companion/API; privacy setting. |
| 13 | **Bookmarks and highlights** | Save a useful answer without copying it | M / S. Mark reply, show in Notes/Saved, export. |
| 14 | **Conversation summaries** | Get the gist of a long chat | M / M / NET. “Summarize this chat” action; confirm before replacing view. |
| 15 | **Muse personas / modes** | Calm focus assistant, playful charm, concise car mode | H / M / SDK. Modes change reply style/prompt, not core safety. |
| 16 | **Guided prompts / daily cards** | Users who do not know what to ask | M / S. Home suggestion chips (weather, timer, news); dismissible. |
| 17 | **Quiet hours and whisper mode** | Late-night use without disturbing others | H / S. Lower volume/cues, dim screen, captions-only option. |
| 18 | **Custom voice shortcuts** | “Start my focus timer”, “Read my last reply” | H / M. Local intent parser for device actions; cloud intents only if SDK supports. |
| 19 | **Sound check / hearing check** | Know whether mic and speaker work before a call | H / S. Play tone + meter + recorded caption test; accessibility friendly. |
| 20 | **Directional microphone awareness** | Show which side of the device the voice comes from | M / L / HW. Needs 4-channel phase/level analysis; validate PDM geometry first. |
| 21 | **Noise and room status hints** | “Too noisy — move closer” or “Mic is clipping” | H / S. Use existing RMS/dBFS and gate; never send raw audio anywhere. |
| 22 | **Auto gain by room** | Quiet voice in a car vs noisy kitchen | M / M. Suggest gain step based on level history, user confirms. |
| 23 | **Call recording / export transcript** | Save a conversation for notes or accessibility | M / L / SEC + SDK. Consent prompt, local file only, clear retention. |
| 24 | **Speech speed / caption sync controls** | Match reading speed to speaking | M / M / SDK. Caption hold time and optional reply length preference. |
| 25 | **Pronunciation dictionary** | Names and acronyms captioned correctly | M / M / SDK + NET. Local preference list. |
| 26 | **Offline fallback answer** | Tell user why a call cannot run offline and show last reply | H / S. Clear offline card and retry, no fake answers. |
| 27 | **Multiple Muse identity slots** | Shared household device with separate pairing | M / L / SEC. Explicit profile switch and separate history; probably Future. |
| 28 | **Voice activity glow on Face** | Calm visual confirmation that Muse hears you | H / S. Uses existing meter; already partly present, add threshold marker. |
| 29 | **“What did I miss?” summary** | Catch up after being away | M / M / SDK. Summarize captions from local session; show sources. |
| 30 | **Scheduled check-in / morning brief** | Daily greeting, weather/reminders via companion | M / M / NET. Requires companion/cloud data source; otherwise skip. |

---

## 2. Muse charm and ambient desk companion

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 31 | **Expressive idle face packs** | The orb/face is the emotional heart of a Muse charm | VH / M. Calm, playful, sleepy, focused, listening, thinking, speaking, proud; no distracting loops. |
| 32 | **Ambient desk clock mode** | Replaces a bedside/desk clock with a friendly face | VH / S. Already planned Round 1; add schedules, date, sunrise/night dimming. |
| 33 | **Focus / Pomodoro timer** | A desk charm that helps start and stop work | VH / S. Wheel sets minutes, center starts/pauses, face changes; chime if speaker, caption always. |
| 34 | **Countdown and multiple timers** | Kitchen and desk utility | H / M. Captions name timer; chime through speaker or visual flash-free alert; stop via any button. |
| 35 | **Breathing / wind-down exercise** | Calm two-minute reset with animated orb | M / S. Gentle expanding orb, no pseudo-medical claims, mute-safe. |
| 36 | **White noise / soundscapes** | Helps sleep or focus when a speaker exists | M / M / HW. Needs audio asset storage and speaker; captions-only mode shows explanation. |
| 37 | **Presence / “do not disturb” face** | Show whether Muse is available to talk | H / S. Focus mode shows a calm sleeping/quiet face and blocks accidental calls. |
| 38 | **Daily greeting face** | Small personal touch in the morning | M / S. Local time-based greeting; no personal data needed. |
| 39 | **Habit and routine prompts** | “Time to stretch”, “Take a breath”, “Stand up” | M / S. Local schedules; no streak guilt or dark patterns. |
| 40 | **Photo / art frame** | Use the 800×480 screen as a small display | M / M. Needs image upload/companion, scaling, burn-in caution; optional slideshow. |
| 41 | **Weather and room glance** | Users look at desk charms for time/weather | M / M / NET. Needs companion or API source; clearly show source and offline fallback. |
| 42 | **Calendar / agenda glance** | See next meeting without opening a phone | H / L / NET. Needs companion/calendar credentials; privacy-first local cache. |
| 43 | **Desk status / notification mirror** | Gentle notice from phone/computer | M / L / NET + SEC. No native Wi-Fi; needs host companion/BLE or USB bridge. |
| 44 | **Sleep timer and quiet schedule** | Screen/speaker calm down automatically | H / S. Display off/ambient window, speaker mute window, captions still wake. |
| 45 | **Nightlight-style dim screen** | Gentle light in a dark room | M / S / HW. Only if panel brightness/color supports it; no promise of LED. |
| 46 | **Muse “moods” by time** | Morning bright, evening warm | M / S. Theme/brightness schedule; respects reduced motion. |
| 47 | **Sound visualizer on Face** | Show mic/audio energy as art | M / S. Uses existing level meter; calm, reduced-motion safe. |
| 48 | **Custom face expressions for calls** | In-call face feels attentive, thinking, happy | H / M. Extend existing phase CSS and face parts; keep legibility. |
| 49 | **Celebration micro-moments** | A tiny delighted reaction to good news or a completed timer | M / S. Optional, short, no confetti overload; respect reduced motion. |
| 50 | **Charm posture / companion cues** | Gentle eye movement toward touch or wheel, sleepy at idle | M / M. Must not distract or reduce contrast; disable in reduced motion. |
| 51 | **Shared household mode** | Family members glance at time/timers | M / M / SEC. Limited shared timers, no shared private transcripts by default. |
| 52 | **Guest / demo mode** | Show off the charm without exposing account or history | H / S. Simulated backend, hidden secrets, clear Demo banner. |
| 53 | **Take-me-with-me travel checklist** | Packing USB-C cable/hub reminder for travel | L / S. Gimmicky; only if a useful widget framework exists. |
| 54 | **Car mount mode** | Larger captions, night palette, one-touch mute, auto-dim | H / S. Brightness/timeout preset, bigger controls, reduce secondary facts. |
| 55 | **Kitchen timer + hands-free notes** | The two most practical non-call uses | VH / M. Timers and voice notes both need clear visible fallback and chimes if speaker. |
| 56 | **Personal mantra / affirmation card** | Small calm text on Face | L / S. User-entered text; no cloud required. |
| 57 | **“Ask Muse” suggestion card** | Helps new users discover voice calls | M / S. Three rotating prompts; hides once user has made calls. |
| 58 | **Wake-up alarm** | Alarm with face and captions | M / M. Needs reliable time/NTP, speaker for alarm or visual-only wake; safety risk if screen asleep? Validate. |
| 59 | **Multi-face theme store** | Community-made faces and icon packs | M / L / SEC. Needs packaging/sandbox rules; do not run arbitrary untrusted JS with root. |
| 60 | **Physical charm accessories** | Stand, magnetic mount, decorative shell | L / Ops. Product/industrial design idea, not firmware; keep ports/cable accessible. |

---

## 3. Controls and input expansions

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 61 | **Complete short / long / hold grammar** | Every button has a second useful job | VH / S. Core Round 1; Round 2 adds rare combos only after usability tests. |
| 62 | **Hold-to-talk via center button** | Walkie-talkie style voice control | H / S. Hold Dial starts listening, release ends; avoid conflicts with long-press global End. |
| 63 | **Hold-to-mute** | Cough or side conversation without tapping twice | H / S. Already in Round 1. |
| 64 | **Wheel speed / acceleration setting** | Fast scroll long transcripts without losing precision | M / S. User setting Slow/Normal/Fast; Validate wheel detent rate. |
| 65 | **Wheel press-and-turn volume** | Adjust volume without opening a sheet | H / M. Hold Dial + turn wheel; show transient slider overlay; needs key hold plus wheel combo. |
| 66 | **Preset long-press shortcuts** | Personal favorites without deep menus | H / M. Remappable: call, mute, output, timer, note, ambient. |
| 67 | **Custom button remapping** | Accessibility and user preference | M / M. Map short/long actions with safe allowlist, reset defaults. |
| 68 | **On-screen control tutorial** | Users learn every hidden gesture | H / S. Interactive tour with live highlights; already Round 1. |
| 69 | **Touch swipe gestures** | Phone-like navigation on a touch screen | H / M / HW. Tabs, quick settings, dismiss; validate palm/scroll conflicts. |
| 70 | **Two-finger / long-press gestures** | Faster shortcuts if panel supports | L / M / HW. Only add if reliable; otherwise skip and document. |
| 71 | **USB keyboard and mouse support** | Easier setup/accessibility when docked | M / M / HW. USB host mode keyboard focuses controls; useful for typing notes. |
| 72 | **Remote control from browser/phone** | Operate from across the room when on USB network | H / L / NET + SEC. Authenticated companion page; token/pairing code; no open LAN control. |
| 73 | **Switch-access / external button input** | Users with limited mobility | M / M / HW. USB HID switch or API input mapping. |
| 74 | **Kid / guest lock** | Prevent accidental calls or factory reset | M / S. Disable preset long presses/actions behind a simple hold code. |
| 75 | **Screen lock / privacy mode** | Hide captions when someone walks by | M / S. One-touch blur/hide caption; any input restores. |
| 76 | **One-hand operation mode** | Car/desk use without reaching touch | H / S. Ensure all common actions reachable via Dial/wheel/Back/Mute/presets only. |
| 77 | **Wheel tick sound option** | Tactile feedback without haptics | L / S. Only if speaker active and sound cues on; default off. |
| 78 | **Gesture bookmarks** | Quick mark/export current reply | L / S. Preset long or API trigger; notification toast. |
| 79 | **Touch calibration / test screen** | Fix dead edges or mis-taps | M / M / HW. Grid test with coordinates and save/cancel. |
| 80 | **“Find my buttons” diagnostic** | Shows which evdev key/wheel event fired | H / S. Helpful on hardware bring-up and troubleshooting. |
| 81 | **Gesture discovery hints** | Subtle on-screen cue when a long press is available | M / S. Show once, not permanently; toggle in settings. |
| 82 | **Physical panic mute** | Instant silence if Muse/TTS is too loud | H / S. Any Mute long hold or long Back? Choose one clear action: Mute hold stops output and mutes mic. |
| 83 | **Wake from Ambient on any input** | One-hand wake without hunting for a power button | H / S. Already Round 1; make debounce reliable. |
| 84 | **Attract/demo loop for store/display** | Show the charm at a maker fair | L / S. Demo data only, exit on any press, no secrets. |
| 85 | **Hardware button wear/usage statistics** | Understand which controls users use and which are dead | L / S / SEC. Local counters only, opt-in diagnostics summary; use to prune UI. |

---

## 4. Screen, visual, and personalization

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 86 | **Theme engine with a few curated themes** | Desk charm should match the room or mood | H / M. Day, Night, High Contrast, Warm; keep token palette, never allow unreadable custom CSS without validation. |
| 87 | **Face/avatar customization** | Personalize the charm’s expressions and eyes | H / M. Color accents, eye styles, mouth styles, accessory; all still show mute/phase clearly. |
| 88 | **Custom clock faces** | Different looks for desk vs car | M / M. Analog/digital/minimal/big; use fixed canvas, no clipped digits. |
| 89 | **Home widget layout presets** | Show what matters: focus timer, calendar, system, last reply | M / M. Drag/reorder or preset layouts; preserves glanceability. |
| 90 | **Icon pack / consistent SVG set** | Full visual polish | M / M. Exportable SVG sprite; every icon labeled and contrast-checked. |
| 91 | **Animation speed / calm mode** | Some users want less or more motion | H / S. Off/Subtle/Full, plus reduced-motion system override. |
| 92 | **High-contrast and large-text modes** | Accessibility for low vision and car glare | H / S. Bigger captions/rows, stronger borders, fewer secondary facts. |
| 93 | **Color-blind safe palettes** | Status readable without red/green | H / S. Add shapes/text; test palettes with contrast tools. |
| 94 | **Localization framework** | Non-English households | H / L. Extract UI strings, RTL layout, keep technical commands stable; requires translation ownership. |
| 95 | **Screen rotation?** | Some desk mounts prefer portrait | L / M / HW. Panel is fixed 480×800 rotated by Weston; only if rotation is reliable and layout tested, else no. |
| 96 | **Screenshot / export current screen** | Share setup/error with support | M / S / SEC. Redact secrets; save via API/export path; user-triggered only. |
| 97 | **Burn-in protection** | Avoid uneven panel wear in Ambient | H / S. Gently shift clock/face a few pixels, dim, sleep timeout. |
| 98 | **Animated idle scenes** | Stars, waves, subtle particles behind orb | L / M. Must be very low CPU and off in reduced motion. |
| 99 | **Notification badges on rail** | Know Chat has a new answer while on another tab | M / S. Small dot with accessible label; clears when visited. |
| 100 | **Progress rings for timers/focus** | Visual sense of time without reading digits | M / S. Ring around orb or clock; text timer always present. |
| 101 | **Setup progress / checklist widget** | New users know what is left | H / S. Shows token, network, Muse pairing, speaker; hides when complete. |
| 102 | **Error illustration set** | Friendly, understandable failures | M / S. Small face illustration + short reason + action; never scary. |
| 103 | **On-device QR / setup link** | Faster token/network setup on phone | H / M / SEC. QR can encode setup URL or SSH hint; needs JS QR generator or precomputed helper; never encode token. |
| 104 | **Firmware update visual state** | Users trust progress | M / S. Honest progress, no fake percentage; reboot screen. |
| 105 | **Typography size settings** | Readability at arm’s length in a car | H / S. Caption and UI scale Small/Medium/Large with layout tests. |
| 106 | **Charm “sleep” face** | Shows device is intentionally idle | M / S. Soft closed eyes, dim, wakes on input; not confused with error/off. |
| 107 | **Screensaver with clock drift** | Prevent burn-in and look calm | M / S. Position drift, time/date/caption, low brightness. |
| 108 | **Visual sound-level history** | Watch mic activity over a few seconds | L / S. Sparkline; optional, keep meter primary. |
| 109 | **Custom boot logo/name** | Personalize device name on setup/About | M / S. Validate against injection; name max length; shown in About only. |
| 110 | **Accessibility focus magnification?** | Low-vision users see focused control larger | L / M. Could scale focus card or caption; validate with accessibility testers. |

---

## 5. Audio and speaker experiences

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 111 | **Per-output volume and mute** | Bluetooth speaker and USB DAC need different levels | H / S. Persist per MAC/device; software gain first, mixer if available. |
| 112 | **Quick volume overlay** | Change volume without leaving current screen | H / S. Hold Dial + wheel or Quick Settings; shows slider and route; captions unaffected. |
| 113 | **Short, pleasant sound cues** | Confirm actions without looking | M / S. Start/end/error/pair/test; optional and speaker-only; captions/toasts always duplicate. |
| 114 | **Speaker test with spoken confirmation** | Verify routing before a call | H / S. Play chime or synthetic “Speaker ready”; show pass/fail. |
| 115 | **Bluetooth speaker equalizer / tone** | Small speakers sound thin | M / L / HW. Needs audio DSP or BlueALSA/ALSA support; protect 512 MB RAM; maybe skip. |
| 116 | **Audio latency tuning** | Lip/caption sync and fast barge-in feel better | H / M / HW. Expose buffer/period presets only if measurable; default safe. |
| 117 | **Headphone vs speaker profile** | Different volume/safety defaults | M / S. Device class headphones → lower default volume; selected per MAC. |
| 118 | **Auto-switch to USB DAC when connected** | Docking a hub should “just work” | H / S. Already auto priority; add toast naming new route. |
| 119 | **Bluetooth multi-device picker** | Switch between desk and kitchen speakers | H / M. Connect on demand, disconnect old if needed; clear busy states. |
| 120 | **A2DP sink bridge via USB DAC** | Use Car Thing as a Bluetooth audio receiver for a wired speaker | M / L / HW. BlueALSA recipe includes a2dp-sink but no internal speaker; plays through USB DAC; verify coexistence/latency and value. |
| 121 | **Local media storage playback** | Play a few WAV/OGG sounds without streaming | L / M / HW. 4 GB storage; no music service integration; soundscapes/cues only. |
| 122 | **Podcast / music playback** | Car Thing was a Spotify player; users may expect media | L / L / NET. No Wi-Fi, no Spotify client; only via companion stream, likely not worth it. |
| 123 | **White-noise library** | Sleep/focus soundscapes | M / M / HW. Small loop assets through `aplay`/mixer; captions show current soundscape. |
| 124 | **Media key control over Bluetooth** | Play/pause/volume from a paired speaker/phone | M / L / SDK + BlueZ. Needs AVRCP/volume integration; validate BlueZ build. |
| 125 | **Output failover history** | Explain why audio moved to captions | M / S. Diagnostics last output event with timestamp. |
| 126 | **Speaker discovery from Home** | Faster pairing without digging into Settings | H / S. Chip/card tap opens Output picker / scan. |
| 127 | **Voice-guided setup** | Help blind/low-vision users configure | M / L / HW. Only when speaker active; never sole guidance; captions mirror every step. |
| 128 | **Audio privacy notice** | Users know when mic/speaker is live | H / S. Persistent mic-active chip, muted face, speaker-active icon; no hidden listening. |
| 129 | **Acoustic echo cancellation** | Better barge-in if speaker is loud | L / L / HW. Half-duplex currently avoids feedback; validate before promising. |
| 130 | **Bluetooth codec status** | Know SBC/AAC and connection quality | M / M / HW. BlueZ/pipewire? BlueALSA transport info; show in Diagnostics, not main UI. |
| 131 | **Audio output test during call setup** | Catch silent speaker before asking a question | M / S. Optional preflight chime; never delays call start; off by default in quiet hours. |
| 132 | **Captions-only “silent mode” shortcut** | Quick switch to captions without forgetting route | H / S. Mute hold/out panel toggles Sound Off; preserves saved speaker setting. |
| 133 | **Bluetooth speaker battery display** | Know when a wireless speaker will die | L / M / HW. BlueZ Battery1 if device exposes it; hide if absent. |
| 134 | **Speaker placement reminder** | “Speaker connected — check volume” after pairing | L / S. One-time onboarding toast, not nagging. |
| 135 | **Sound cue pack themes** | Different chime personalities | L / S. Tiny synth assets, volume-normalized, off by default. |

---

## 6. Connectivity, companion, and integrations

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 136 | **Companion web app on USB network** | Configure from laptop/phone without SSH | VH / L / NET + SEC. Host served from device over USB gadget IP with pairing code; never expose unauthenticated control; captions stay on kiosk. |
| 137 | **One-time setup link / QR** | Faster token and network setup | H / M / SEC. QR shows setup URL/SSH command only; token entry still on trusted host; never display token in QR. |
| 138 | **Phone companion via USB/BLE bridge** | Notifications, calendar, weather without Wi-Fi | H / L / NET + SEC + SDK. Needs a companion host; Car Thing has no Wi-Fi; BLE bandwidth is limited. |
| 139 | **Local REST/SSE API console** | Makers and integrators automate the charm | H / M. Already API exists; add documented examples, auth for network use, action parity. |
| 140 | **Home Assistant / MQTT bridge** | Integrate with smart home dashboards | M / L / NET + SEC. Requires network host/bridge; expose limited entities, not raw shell. |
| 141 | **USB Wi-Fi dongle support** | Let the charm join home network | H / L / HW. Depends on kernel/BSP drivers and power; not in current image; validate hardware first. |
| 142 | **USB Ethernet setup guide** | Stable network in host mode | H / S. Already docs/DHCP; add UI status and host sharing helper. |  
| 143 | **Automatic network diagnostics** | Tell user exactly why Muse cannot connect | H / M. Route/IP/DNS/TLS/HTTP checks with plain-language result. |
| 144 | **Network time sync status** | Clock/timers need correct time | H / S. Show NTP state and last sync; manual time set if offline (if needed). |
| 145 | **Hostname / device name settings** | Easier to find on network/Bluetooth | M / S. Validate hostname; apply on reboot; show in About/pairing name if safe. |
| 146 | **Bluetooth device inventory** | See all paired devices, not just speakers | H / S / HW. List phones/controllers as hidden/secondary with Forget; reduce confusion. |
| 147 | **Muse pairing diagnostics** | Explain BLE advertising/pairing failures | H / M / HW. Show adapter powered, advertising state, GATT service, last error; link to fallback. |
| 148 | **OTA update check and channel** | Keep device current without reflash | H / L / NET + SEC. Depends on SWUpdate/server; verify signatures and rollback. |
| 149 | **Scheduled update window** | Update overnight while docked | M / M. Never interrupt active call; confirm/auto setting. |
| 150 | **Settings backup and restore** | Move settings to a new image/device | M / M / SEC. Export non-secret settings + optionally pairing/token with explicit warning and encryption/0600. |
| 151 | **USB storage export** | Save transcript/logs/settings to flash drive | M / M / HW. Host mode mount read/write safely; validate filesystems; unmount cleanly. |
| 152 | **Remote support tunnel** | Help a family member debug | L / L / SEC. SSH over USB is default; remote tunnel must be opt-in, expiring, visible. |
| 153 | **Companion screenshot / status page** | Support without SSH | M / M / NET + SEC. Read-only status page or screenshot endpoint with auth. |
| 154 | **Bluetooth tethering from phone** | Network without USB internet sharing, for devices that support PAN | M / L / HW. BlueZ PAN support uncertain; validate before promising. |
| 155 | **USB role auto-detection** | Detect DAC/hub and suggest host mode | H / M / HW. Probe USB devices in device mode? Role is fixed by kernel/DT; only suggest, never auto-switch without confirm. |
| 156 | **Quick tunnel / local web preview link** | Developer tests simulator on LAN | L / S. Simulator already can bind 0.0.0.0; device must stay loopback. |
| 157 | **Bluetooth speaker reconnect on boot** | No daily Settings trip | H / M / HW. BlueZ trusted reconnect + daemon auto-connect; busy guards; fallback captions. |
| 158 | **Muse token rotation helper UI** | Replace expiring token safely | H / M / SEC. Step-by-step command, verify presence/validity, never display; keep pairing. |
| 159 | **Multi-device family sharing?** | Shared device sees multiple Muse nodes | L / L / SEC. Likely not worth complexity; one identity per gadget as SDK design. |
| 160 | **Public/community status API** | Maker dashboards monitor calls/system | L / M / SEC. Read-only local metrics; opt-in, no secrets/transcripts. |

---

## 7. Privacy, security, accounts, and accessibility

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 161 | **Privacy dashboard** | One place to see mic live, transcript storage, Bluetooth trust, token presence | VH / S. Shows what is stored and clear/delete actions; no secrets displayed. |
| 162 | **Transcript retention controls** | Decide whether history survives reboot | H / S. Off / session only / 100 entries; clear wipes both. |
| 163 | **One-touch clear transcript** | Privacy in shared rooms | H / S. Confirm or undo toast; removes memory/persisted copy. |
| 164 | **Explicit pairing warning for Just Works** | Bluetooth pairing has no MITM protection | H / S. Show short warning in Help; trust only selected device; forget clears trust. |
| 165 | **Device lock / guest passcode** | Stop others changing settings or resetting | M / M / SEC. Simple PIN for Settings long-press/reset; physical controls remain for call/mute/Back. |
| 166 | **Token inventory and health** | Know if Muse token is valid before a call | H / S. Presence/validity, last checked, no token value; wizard action. |
| 167 | **Safe diagnostics export** | Share logs without leaking secrets | H / M / SEC. Redact tokens, pairing keys, authorization headers, personal transcripts; preview before save. |
| 168 | **Local-only mode** | Use timers/face/clock without any Muse cloud | H / M / NET. Disable call features cleanly, show Offline/Local badge, keep captions for local prompts, and never fake Muse replies. |
| 169 | **Secure update verification** | Prevent tampered OTA image | H / L / SEC. Signed payload verification and rollback; only if OTA implemented. |
| 170 | **Screen privacy blur** | Hide transcript/caption quickly | M / S. Touch/hotkey blurs content until wake; no false security claims. |
| 171 | **Accessibility statement** | Know what is supported | H / S. Document physical-only, touch-only, captions, contrast, reduced motion, screen reader support status. |
| 172 | **Screen reader / spoken UI guidance** | Blind/low-vision setup and use | M / L / HW. Web UI ARIA and optional audio prompts via speaker; never rely on audio alone. |
| 173 | **Large text / zoom for settings** | Readable from car distance | H / S. Scale UI tokens, test at 800×480, avoid clipped buttons. |
| 174 | **Color-blind palette test** | Status still readable | H / S. Add icon/shape/text patterns; automated contrast checks. |
| 175 | **One-handed physical-only flow** | Use without looking/touching screen | H / S. Round 1 grammar plus help card. |
| 176 | **Tremor / debounce tolerance** | Avoid accidental double presses | M / S. Debounce long press/wheel; configurable short-press threshold. |
| 177 | **Child-safe mode** | Limit calls/settings for kids | L / S. Hide cloud calls or mute mic, block resets; caretaker unlock. |
| 178 | **Caregiver remote status** | Check device online/working for family member | L / L / NET + SEC. Opt-in read-only status, no transcript access by default. |
| 179 | **Panic / quick quiet** | Immediately stop sound and mic | H / S. Long Mute stops output + mutes mic, shows Quiet screen; clear resume. |
| 180 | **Data deletion guide** | Know how to wipe everything before selling | H / S. Factory reset levels + flash instructions + what remains. |

---

## 8. Productivity, utilities, car, and daily-life scenarios

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 181 | **Desk timer dashboard** | See running timer/focus state at a glance | H / S. Top card or ring; survives tab changes; captions alert. |
| 182 | **Voice notes inbox** | Capture ideas without a phone | VH / M. List, read on screen, delete, export; local storage. |
| 183 | **Shopping / task checklist** | Check off items with wheel/center | M / M. Needs text input via API/companion; wheel toggles, center checks. |
| 184 | **Daily agenda card** | Next appointment on Home | M / L / NET. Needs calendar source; privacy controls. |
| 185 | **Weather card and voice answer** | Practical daily glance | M / M / NET. Needs API/companion source; offline fallback “unavailable”. |
| 186 | **Traffic / commute glance** | Useful car-mounted desk gadget | L / L / NET. Needs location/route source; uncertain hardware GPS; probably companion-fed. |
| 187 | **Car mode** | Safe driving glance: big captions, dim at night, one-touch mute | H / S. Enlarged controls, night palette, reduced facts, auto-brightness if supported. |
| 188 | **Parked / passenger mode** | Avoid accidental calls while driving alone | M / S. Optional lock/confirm; never block mute/end. |
| 189 | **Drive-away reminder** | “Connect your phone”/“Park safely” style reminder | L / S. Only if location/phone link exists; avoid nagging. |
| 190 | **Kitchen mode** | Big timer, messy-hand touch, high volume | H / S. Large buttons, timers, speaker-friendly cues, captions for noisy rooms. |
| 191 | **Bedside mode** | Quiet clock, no bright status chips | M / S. Ambient + quiet hours + dim schedule. |
| 192 | **Focus mode** | DND face, Pomodoro, dim notice area, muted cues | H / M. Clear exit, no calls requested during focus unless user starts one. |
| 193 | **Break reminder** | Gentle movement/eye-rest prompt | M / S. Schedule + local timer; optional chime, captions. |
| 194 | **Medication / routine reminder** | Practical care reminder | L / M / SEC. High reliability needed; don't claim medical safety; local only by default. |
| 195 | **Study / language practice** | Repeat phrases, pronunciation captions | M / L / SDK + NET. Needs SDK voice and language support. |
| 196 | **Quick notes by preset** | Long preset opens note capture | H / M. Press to start/stop dictation; transcript saved as note. |
| 197 | **Timer presets** | One touch for 5/10/25 min | H / S. Wheel selects, center starts; captions confirm. |
| 198 | **Alarm clock with captions** | Wake with face/clock and optional sound | M / M. Reliable time source, repeating schedule, visual alert; validate sleep/wake behavior. |
| 199 | **Stopwatch / lap timer** | Simple utility | M / S. Center start/lap, wheel reset confirm; captions. |
| 200 | **Unit/currency/calculator via voice** | Handy desk queries | M / SDK + NET. Mostly cloud answer; show captions and math steps. |
| 201 | **Local device how-to answers** | “How do I pair Bluetooth?” answers from local docs | H / M. Local help intent opens the exact Control Legend/setup step; no cloud needed. |
| 202 | **“Where am I?” status summary** | One-shot local summary of device health | H / S. Reads offline/online, speaker route, mic, pairing; captions + optional speech. |
| 203 | **Routine trigger actions** | Morning: clock/weather/brief; Night: ambient/dim | L / M / NET. Local schedules for device actions; external data optional. |
| 204 | **Chore / countdown transitions** | Visual transition when timer ends | M / S. Flash-free full-screen caption; sound only if speaker active. |
| 205 | **Cooking conversion / measurement** | Kitchen helper via voice | L / SDK. Mostly cloud; low priority. |
| 206 | **Accessibility switch scanning** | Hands-free controls with one switch | M / L / HW. Highlight controls automatically; physical/USB input activates. |
| 207 | **Guest kids’ timer** | “Five more minutes” style timer | L / S. Simple, safe, visual. |
| 208 | **Shared desk mode** | Any household member can use without changing Muse account | L / L / SEC. Guest session with no transcript persistence; likely Future. |
| 209 | **Car power-loss recovery** | Resume idle safely after USB power cut | H / M / HW. Boot fast to Home, settings persist, call never falsely resumes. |
| 210 | **Offline charm mode** | Full clock/face/timers when no network | H / S. No Muse call; local features work; clear offline badge. |

---

## 9. Developer, community, and lifecycle ideas

| # | Idea | Why a user wants it | Value / effort / notes |
| --- | --- | --- | --- |
| 211 | **Theme/icon plugin format** | Community creativity without breaking safety | M / L / SEC. Declarative themes/assets only, no arbitrary root JS; validation and rollback. |
| 212 | **Local automation hooks / webhooks** | Timer ends → smart light; call ends → log | M / L / NET + SEC. Opt-in HTTP hooks with allowlist, timeouts, no secrets exposed. |
| 213 | **Scriptable simulator** | Fast UI tests and demos | H / S. Scenario files for states/errors/screenshots; Playwright helpers. |
| 214 | **Diagnostic bundle command** | One SSH command for support | H / S. Redacted logs/state/hardware summary. |
| 215 | **Developer mode toggle** | Hide advanced tools from normal users | H / S. Unlocks diagnostics/logs/API playground; visible badge. |
| 216 | **API tokens for companion/network use** | Safe remote control | H / M / SEC. Revocable tokens, scoped actions, no raw token in browser URL. |
| 217 | **Local API documentation page** | Makers can build integrations | M / S. Served loopback or companion with examples; schema generated from code/tests. |
| 218 | **Community faces/themes gallery** | Share personalization | L / L / SEC. Curated downloads, checksum/signing, offline install via USB; no auto-execute. |
| 219 | **Hardware self-test wizard** | Verify a used/refurbished unit | H / M / HW. Screen colors/touch, every button, wheel, mics, speaker route, Bluetooth, USB, thermal. |
| 220 | **On-device error code help** | User sees why something failed | H / S. Each error has short text + “What to do” (no cryptic codes only). |
| 221 | **Crash/restart reason display** | Trust after an unexpected restart | M / M / HW. Detect previous unclean shutdown, show calm notice in Diagnostics. |
| 222 | **Safe mode / minimal kiosk** | Recover if Chromium/UI fails | H / M / HW. Boot minimal UI or service health screen if faceplate fails. |
| 223 | **A/B or rollback update** | Recover from bad image | H / L / HW. Depends BSP/SWUpdate; verify before promising. |
| 224 | **Factory test fixture mode** | Batch test devices after flashing | L / M / HW. Scripted hardware checks, results log. |
| 225 | **Release channels** | Stable/beta testers | M / M / SEC. Channel setting + signed builds; no silent downgrade. |
| 226 | **Docs in repo + on device stay generated from one source** | Avoid stale copy | H / M. Control/table fragments shared or checked by tests. |
| 227 | **Translation contributions** | Community localization | M / L. String catalog + review process; RTL testing. |
| 228 | **Accessory ecosystem guidance** | Users buy the right hub/cable/speaker | H / S. Published compatible powered hub/Y-cable/Bluetooth speaker notes; no vendor lock-in. |
| 229 | **End-of-life / resale wipe guide** | Safe transfer | M / S. Full reset + reflash steps + data checklist. |
| 230 | **Community issue templates / logs** | Faster bug reports | M / S. Bug template asks hardware validation row, diagnostics bundle, screenshot. |
| 231 | **Telemetry-free by default pledge** | Privacy trust | H / S. No analytics; opt-in local counters only; document clearly. |
| 232 | **Accessibility feedback loop** | Real users shape the charm | M / S. Test script with keyboard/touch-only/low-vision users; record gaps. |
| 233 | **Repairability / parts notes** | Keep older devices alive | M / S. Document known hardware limits, screen/burn-in care, power requirements. |
| 234 | **Offline documentation snapshot** | Help works without network | H / S. Control Legend and troubleshooting stored locally in web assets. |
| 235 | **“Muse Charm” starter kit concept** | Productize the experience | L / Ops. Device + stand + USB-C hub + speaker recommendation + quick-start card + privacy note. |

---

## 10. Prioritized shortlist — what to explore after Round 1

### 10.1 Quick wins (high value, small effort, low hardware risk)

1. **#5 Replay last reply** (buffer response audio or replay text/caption): makes missed words painless.
2. **#33/#34/#197 Focus and countdown timers** with caption alerts and optional chime: turns the charm into a useful desk tool.
3. **#9/#182 Voice notes** saved locally and readable in Chat/Notes: practical, local, no cloud.
4. **#62 Hold-to-talk** and **#65 wheel volume**: complete the physical control dream.
5. **#111/#112 Per-output volume + quick overlay**: everyday speaker usability.
6. **#157 Auto-reconnect Bluetooth speaker**: removes daily friction.
7. **#161 Privacy dashboard + #162 retention + #163 clear**: trust and control.
8. **#201 Local how-to answers + #234 offline docs**: help works with no network.
9. **#32/#33/#44 Ambient schedule + focus face**: the charm becomes pleasant to leave on.
10. **#219 Hardware self-test wizard**: essential for validating and supporting units.

### 10.2 High-value bets (need design or hardware validation)

| Idea | Value | Main dependency / risk |
| --- | --- | --- |
| #136 Companion web app over USB network | Very high: setup and control without SSH | Auth design, USB networking, security review |
| #1 Wake word | Very high hands-free | SDK wake-word path, mic quality, privacy UX, false-trigger tuning |
| #3 Continuous follow-up + #4 barge-in | High natural conversation | SDK support, echo/half-duplex behavior, latency |
| #10 Timers/reminders by voice | High daily utility | Local intent parser + reliable time + speaker fallback |
| #137/QR setup + token wizard | High onboarding ease | QR generation, secret-free URL, docs |
| #42 Calendar / #41 Weather via companion | High glance value | Network host source, OAuth/storage, privacy |
| #148/#149 OTA updates | High maintenance ease | SWUpdate server/signing/rollback validation |
| #141 USB Wi-Fi dongle | High connectivity freedom | Kernel/BSP drivers, power, image size |
| #120 A2DP sink bridge via USB DAC | Niche but clever reuse | BlueALSA sink + USB DAC + radio coexistence |
| #211 Theme/face plugin format | High community value | Sandbox/asset validation, no root JS |

### 10.3 What “Muse charm” should feel like

- **Alive but quiet:** the face reacts softly to listening, thinking, speaking,
  mute, error, focus, and sleep. It never demands attention with flashing or
  loud loops.
- **Useful at a glance:** time, date, current caption, timer, speaker route, mic
  state, and Muse link are readable from across a desk or car.
- **Good with hands or voice:** every daily action has a physical path, a touch
  path, and (where SDK permits) a voice path.
- **Honest about hardware:** no fake battery, fake light sensor, fake music
  service, or fake cloud status. When Bluetooth or network is missing, it says
  so and offers the next step.
- **Calm when silent:** with no speaker, captions and visual state still make
  the charm complete. With a speaker, sound adds warmth without replacing text.
- **Private by default:** local timers/notes/clock work offline; cloud calls need
  an explicit Muse setup; transcripts and Bluetooth trust are easy to clear.

---

## 11. Anti-goals and cautions

Do **not** build these without a strong user reason and validation:

- **Always-on cloud listening without a clear mute and wake indicator.**
- **A fake battery gauge, light sensor, LED animation, or haptic promise** when
  the hardware does not expose one.
- **Music streaming / Spotify replacement** on 512 MB RAM and no Wi-Fi; it turns
  a focused voice charm into a poor media player.
- **A general app platform or browser** on the kiosk; keep the experience
  bounded, glanceable, and reliable.
- **Remote control exposed without authentication** just because USB networking
  exists. Keep device API on loopback unless an authenticated companion is built.
- **Arbitrary root plugin execution.** Themes/plugins must be declarative or
  sandboxed assets with rollback.
- **Dark-pattern streaks, nagging notifications, or attention farming** on a
  calm desk charm.
- **Feature bloat that hides the primary path:** Talk, Mute, Captions, Speaker
  route, End. Those must always stay one press or one glance away.
- **Overpromising wake word, smart-home control, or calendar sync** before the
  SDK and network path exist.

---

## 12. Discovery experiments and hardware validation

Run these small experiments before committing to Round 2 builds:

1. **Input timing study:** implement down/up/long/hold in a branch; measure
   physical key repeat, wheel detents, accidental long presses, and comfort of
   750 ms threshold on real hardware.
2. **Radio coexistence matrix:** BLE Muse pairing before/after/during A2DP
   connect; play audio and open Muse pairing; record failures and recovery.
   Decide whether the UI must explain a single-role limit.
3. **Speaker/volume reality check:** verify BlueALSA PCM playback, USB DAC
   playback, software gain range, chimes, and output test on real speakers.
4. **Display control probe:** find real backlight/panel control paths, brightness
   steps, night mode feasibility, touch points, and burn-in behavior.
5. **USB role probe:** confirm `superbird-usb-role` behavior, reboot requirement,
   hub/DAC/Ethernet combinations, and safe rollback from a bad mode.
6. **Wake-word feasibility:** confirm SDK capability, mic quality, false-trigger
   rate, CPU/RAM use, and half-duplex interaction before adding a wake UI.
7. **Companion auth spike:** prototype a read-only status page over USB network
   with a pairing code; test exposure, HTTPS/loopback tunnel options, and reset.
8. **Update path spike:** determine whether OTA/SWUpdate service exists in the
   image; if not, keep Updates honest and document USB flash flow.
9. **Timer/alert reliability:** test long-running timers across suspend/reboot,
   screen sleep, and speaker disconnect; captions must always alert visually.
10. **Accessibility session:** test captions-only, touch-only, physical-only,
    reduced motion, and screen-reader basics with real users.

---

## 13. Round 2 north-star checklist

A lovely Muse charm in daily use should pass this checklist:

- [ ] I can start/end a call without looking, and captions always tell me what
      happened.
- [ ] I can mute instantly, know when I am muted, and never wonder if the mic is
      live.
- [ ] Every button, the wheel, and the wheel center press does something useful
      and is explained on the device.
- [ ] I can pair a speaker, see its state, switch outputs, test sound, and still
      use the device when audio fails.
- [ ] I can set a timer, take a note, or check the clock without a phone or
      cloud account.
- [ ] I can see why Muse is not working and the next step, without reading logs.
- [ ] I can leave it on a desk in a calm ambient mode that feels like a charm,
      not a tiny TV.
- [ ] I can clear my data, trust only devices I chose, and understand what is
      stored.
- [ ] Setup takes minutes: network, token, Muse pairing, speaker, controls tour.
- [ ] Nothing on the device is wasted, fake, hidden, or dead.

This checklist is the filter for every Round 2 idea: if an idea does not make a
user’s daily use calmer, clearer, or more capable, it waits.
