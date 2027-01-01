/* Muse Thing faceplate controller: talks to musethingd over HTTP + SSE. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const app = $("app");

  const PHASE_LABEL = {
    idle: "Idle",
    starting: "Starting",
    listening: "Listening",
    thinking: "Thinking",
    speaking: "Speaking",
  };

  let state = null;
  let source = null;
  let toastTimer = null;
  let connectionTimer = null;
  let bootDone = false;
  let lastTranscriptSig = "";
  let lastBluetoothSig = "";
  let lastRenderedTab = null;
  let chatFollow = true;
  let currentFocus = null;
  let focusScopeKey = "";
  let lastOutputSig = "";
  let legendTab = "buttons";
  let lastOverlaySeen = null;
  let forgetConfirmMac = null;
  let forgetConfirmTimer = null;
  function clearForgetConfirm() {
    forgetConfirmMac = null;
    if (forgetConfirmTimer) clearTimeout(forgetConfirmTimer);
    forgetConfirmTimer = null;
  }
  const simKeys = new Map();

  // ------------------------------------------------------------------
  // Helpers
  // ------------------------------------------------------------------
  function setText(target, text) {
    const node = typeof target === "string" ? $(target) : target;
    if (!node) return;
    const value = String(text == null ? "" : text);
    if (node.textContent !== value) node.textContent = value;
  }

  function setChip(id, text, tone) {
    const chip = $(id);
    if (!chip) return;
    chip.classList.remove("tone-ok", "tone-warn", "tone-accent", "tone-live");
    if (tone) chip.classList.add("tone-" + tone);
    setText(id + "-text", text);
  }

  function setPill(id, text, tone) {
    const pill = $(id);
    if (!pill) return;
    setText(pill, text);
    if (tone) pill.dataset.tone = tone;
    else delete pill.dataset.tone;
  }

  function clamp(value, lo, hi) {
    return Math.max(lo, Math.min(hi, value));
  }

  function fmtTimer(totalSeconds) {
    const s = Math.max(0, Math.floor(totalSeconds));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  }

  function fmtDb(db) {
    if (typeof db !== "number" || !Number.isFinite(db) || db <= -89.5) return "−90 dBFS";
    return "−" + String(Math.abs(Math.round(db))) + " dBFS";
  }

  function fmtGain(value) {
    const n = Number(value) || 0;
    return (n > 0 ? "+" : "") + n + " dB";
  }

  function fmtGate(value) {
    return ({ 0: "Open", 300: "Medium", 800: "High" })[Number(value)] || String(value);
  }

  function fmtTimeout(seconds) {
    const s = Number(seconds);
    if (s === 60) return "1 min";
    if (s === 180) return "3 min";
    if (s === 300) return "5 min";
    return s + " s";
  }

  function fmtWakeSensitivity(value) {
    return ({ low: "Low", default: "Default", high: "High" })[value] || String(value || "Default");
  }

  function shortLabel(label) {
    const text = String(label || "").replace(/\s*\((?:plughw:[^)]*|Bluetooth)\)\s*$/, "");
    return text.length > 20 ? text.slice(0, 19) + "…" : text;
  }

  function outputShort(output) {
    if (!output) return "Captions";
    if (output.kind === "sim") return "Simulator";
    if (output.kind === "none") return "Captions";
    if (output.offline || (output.kind === "bluetooth" && output.connected === false)) return "Captions";
    return shortLabel(output.label || output.resolved || "Speaker");
  }

  function selectedOutputLabel(output, selected) {
    if (selected === "auto") {
      if (output && output.kind === "none") return "Auto · captions";
      if (output && output.kind === "bluetooth") return "Auto · Bluetooth";
      return "Auto";
    }
    if (selected === "none") return "Captions only";
    if (output && output.offline_kind === "bluetooth") return "Bluetooth offline";
    if (output && output.offline_kind === "usb") return "USB offline";
    if (output && output.kind === "bluetooth" && output.connected === false) return "Bluetooth offline";
    return shortLabel(output && output.label ? output.label : selected);
  }

  function outputSub(output, selected) {
    if (!output) return "";
    if (output.error) return "Failed: " + output.error;
    if (output.offline_kind === "bluetooth" || (output.kind === "bluetooth" && output.connected === false)) return "Offline — captions fallback";
    if (output.offline_kind === "usb") return "USB speaker offline — captions fallback";
    if (output.kind === "none") return "Replies show as captions";
    if (selected === "auto") return "Auto → " + shortLabel(output.label || "Captions");
    return shortLabel(output.label || selected);
  }

  function networkChip(net) {
    if (!net || net.online === null || net.online === undefined) return ["Network…", ""];
    if (!net.online) return ["Offline", "warn"];
    if (net.usb || String(net.iface || "").startsWith("usb")) return ["USB tether", "ok"];
    return [net.iface || "Online", "ok"];
  }

  function networkDetail(net) {
    if (!net || net.online === null || net.online === undefined) return "Checking network…";
    if (net.iface && net.ip) return net.iface + " · " + net.ip;
    if (net.ip) return String(net.ip);
    if (net.usb) return "USB tether";
    return net.online ? "Online" : "No network route";
  }

  function displayPhase(st) {
    const p = st.call.phase;
    if (st.call.active && st.audio.muted && (p === "listening" || p === "thinking")) return "Muted";
    return PHASE_LABEL[p] || "Idle";
  }

  function phaseTone(st) {
    if (st.call.active) return "phase";
    if (st.call.error) return "warn";
    return null;
  }

  function heroCopy(st) {
    const c = st.call;
    const muted = !!st.audio.muted;
    const paired = !!st.muse.paired;
    if (!c.active) {
      if (c.error) return { state: "Couldn't connect", sub: "Tap the button to try again." };
      if (!paired && !st.sim) return { state: "Not linked yet", sub: "Open Settings to pair your Muse." };
      if (muted) return { state: "Microphone is muted", sub: "Press M or unmute in Settings." };
      return { state: "Ready when you are", sub: "Press the dial and just talk." };
    }
    if (c.phase === "starting") {
      return { state: "Connecting to Muse…", sub: "Opening a private voice channel." };
    }
    if (muted && (c.phase === "listening" || c.phase === "thinking")) {
      return { state: "Muted", sub: "Press M to let Muse hear you again." };
    }
    if (c.phase === "listening") return { state: "Listening", sub: "Just talk. Pause when you finish." };
    if (c.phase === "thinking") return { state: "Thinking", sub: "Muse is working on an answer." };
    if (c.phase === "speaking") {
      const out = st.audio && st.audio.output;
      const audible = out && out.kind !== "none" && out.kind !== "sim" && !out.text_only && !out.error;
      return {
        state: "Speaking",
        sub: audible ? "Audio plays on the speaker. Captions stay on screen." : "Muse's words show as live captions.",
      };
    }
    return { state: "Ready", sub: "" };
  }

  function chatSideSub(st) {
    const c = st.call;
    const muted = !!st.audio.muted;
    if (!c.active) {
      if (c.error) return "Check the message on Home, then try again.";
      if (!st.muse.paired && !st.sim) return "Pair your Muse in Settings to start a call.";
      return "Muse's replies appear here as it speaks.";
    }
    if (c.phase === "starting") return "Opening the voice channel…";
    if (c.phase === "thinking") return "Muse is working on an answer.";
    if (c.phase === "speaking") return muted ? "Muse is speaking. Your mic is muted." : "Muse is speaking.";
    if (muted) return "Microphone is muted. Press M to unmute.";
    return "Muse is listening. Just talk.";
  }

  function nowNote(st) {
    const c = st.call;
    if (c.active) {
      if (c.phase === "starting") return "Opening voice channel";
      if (c.phase === "listening") return st.audio.muted ? "Muted" : "Listening for your voice";
      if (c.phase === "thinking") return "Muse is thinking";
      if (c.phase === "speaking") return "Muse is speaking";
      return "In a call";
    }
    if (c.error) return "Call failed";
    if (c.reason_text) return c.reason_text;
    return "No active call";
  }

  // ------------------------------------------------------------------
  // Rendering
  // ------------------------------------------------------------------
  function render() {
    if (!state) return;
    const st = state;
    const c = st.call;
    const audio = st.audio;
    const mic = audio.mic;
    const output = audio.output;
    const muse = st.muse;
    const pairing = st.pairing;
    const net = st.network || {};
    const sys = st.system || {};
    const settings = st.settings || {};

    const phase = c.phase;
    app.dataset.tab = st.tab;
    app.dataset.phase = phase;
    app.dataset.muted = audio.muted ? "true" : "false";
    app.dataset.call = c.active ? "true" : "false";
    app.dataset.mode = st.mode;
    applyLevel(mic.level);

    document.querySelectorAll(".rail-btn").forEach((btn) => {
      if (btn.dataset.tab === st.tab) btn.setAttribute("aria-current", "true");
      else btn.removeAttribute("aria-current");
    });

    // ---- Top status chips
    if (st.sim) setChip("chip-muse", "Simulator", "accent");
    else if (pairing.open || pairing.busy) setChip("chip-muse", "Pairing…", "accent");
    else if (muse.paired) setChip("chip-muse", "Muse linked", "ok");
    else setChip("chip-muse", "Not paired", "warn");

    const [netText, netTone] = networkChip(net);
    setChip("chip-net", netText, netTone);

    if (audio.muted) setChip("chip-mic", "Mic muted", "warn");
    else if (mic.active) setChip("chip-mic", "Mic live", "live");
    else if (mic.error) setChip("chip-mic", "Mic error", "warn");
    else if (st.sim) setChip("chip-mic", "Sim mic", "");
    else setChip("chip-mic", "Mic ready", "");

    if (st.sim) setChip("chip-out", "Simulator", "accent");
    else if (output.error) setChip("chip-out", "Speaker failed", "warn");
    else if (output.offline_kind === "bluetooth" || (output.kind === "bluetooth" && output.connected === false)) setChip("chip-out", "BT offline", "warn");
    else if (output.offline_kind === "usb") setChip("chip-out", "USB offline", "warn");
    else if (output.kind === "none" || output.text_only) setChip("chip-out", "Captions", "");
    else setChip("chip-out", outputShort(output), "ok");

    // ---- Home hero
    setText("hero-eyebrow", st.sim ? "MUSE ON CAR THING · DEMO" : "MUSE ON CAR THING");
    const copy = heroCopy(st);
    setText("hero-state", copy.state);
    setText("hero-sub", copy.sub);
    const talkLabel = c.active ? (c.starting ? "Cancel" : "End conversation") : "Start conversation";
    setText("talk-btn-text", talkLabel);
    setText("chat-talk-text", talkLabel);
    const talkBtn = $("talk-btn");
    talkBtn.setAttribute("aria-label", talkLabel);
    const heroError = $("hero-error");
    const errorText = !c.active && c.error ? c.error : "";
    heroError.hidden = !errorText;
    if (errorText) setText(heroError, errorText);
    else setText(heroError, "");

    // ---- Home dashboard
    setPill("now-pill", displayPhase(st), phaseTone(st));
    setText("now-note", nowNote(st));

    if (pairing.open) {
      setPill("dash-muse-pill", "Pairing…", "accent");
      setText("dash-muse-main", pairing.ble_name || "Bluetooth setup open");
      const left = typeof pairing.seconds_left === "number" ? pairing.seconds_left : 0;
      setText("dash-muse-sub", fmtTimer(left) + " left");
    } else if (st.sim) {
      setPill("dash-muse-pill", "Simulated", "accent");
      setText("dash-muse-main", "Demo Muse · no account needed");
      setText("dash-muse-sub", "Synthetic answers drive the faceplate.");
    } else if (muse.paired) {
      setPill("dash-muse-pill", "Linked", "ok");
      setText("dash-muse-main", muse.node_id ? "Node " + muse.node_id : "Muse linked");
      setText("dash-muse-sub", muse.sdk_version ? "Muse SDK " + muse.sdk_version : "Ready for voice calls.");
    } else {
      setPill("dash-muse-pill", "Not paired", "warn");
      setText("dash-muse-main", "Open Settings to pair");
      setText("dash-muse-sub", muse.problem
        ? muse.problem
        : (muse.sdk_token_present ? "Tap Pair with Muse in Settings." : "Add an SDK token first."));
    }

    if (audio.muted) setPill("dash-mic-pill", "Muted", "warn");
    else if (mic.active) setPill("dash-mic-pill", "Live", "live");
    else if (mic.error) setPill("dash-mic-pill", "Error", "warn");
    else setPill("dash-mic-pill", "Standby", null);
    setText("dash-mic-main", st.sim
      ? "Simulated microphone"
      : mic.channels + "-mic array · " + Math.round((mic.rate || 16000) / 1000) + " kHz");
    setText("dash-mic-db", fmtDb(audio.muted ? -90 : mic.dbfs));

    if (st.sim || output.kind === "sim") {
      setPill("dash-out-pill", "Simulator", "accent");
      setText("dash-out-main", "No speaker in demo");
      setText("dash-out-sub", "Replies show as captions.");
    } else if (output.error) {
      setPill("dash-out-pill", "Captions", "warn");
      setText("dash-out-main", "Speaker unavailable");
      setText("dash-out-sub", output.error);
    } else if (output.offline_kind === "bluetooth" || (output.kind === "bluetooth" && output.connected === false)) {
      setPill("dash-out-pill", "Offline", "warn");
      setText("dash-out-main", "Bluetooth speaker offline.");
      setText("dash-out-sub", "Captions stay on. Reconnect the speaker in Settings.");
    } else if (output.offline_kind === "usb") {
      setPill("dash-out-pill", "Offline", "warn");
      setText("dash-out-main", "USB speaker offline.");
      setText("dash-out-sub", "Captions stay on. Reconnect the DAC or pick another speaker.");
    } else if (output.kind === "none" || output.text_only) {
      setPill("dash-out-pill", "Captions", null);
      setText("dash-out-main", "Live captions on screen.");
      setText("dash-out-sub", "Captions are always on. Pick a speaker in Settings for sound.");
    } else {
      setPill("dash-out-pill", output.kind === "bluetooth" ? "Bluetooth" : "Speaker", "ok");
      setText("dash-out-main", shortLabel(output.label));
      setText("dash-out-sub", "Muse's replies play aloud. Captions stay on screen.");
    }

    setPill("dash-sys-pill", sys.model || "Car Thing", null);
    setText("dash-temp", typeof sys.temp_c === "number" ? Math.round(sys.temp_c) + "°C" : "—");
    setText("dash-mem", typeof sys.mem_used_pct === "number" ? Math.round(sys.mem_used_pct) + "%" : "—");
    setText("dash-net", net.online === null || net.online === undefined ? "…" : (net.online ? (net.usb ? "USB" : (net.iface || "Up")) : "Offline"));

    const lastReply = st.last_reply;
    setText("dash-last-reply", lastReply && lastReply.text
      ? lastReply.text
      : "Nothing yet. Start a conversation and Muse's words will appear here.");
    if (lastReply && lastReply.text) {
      if (!lastReply.final) setPill("dash-last-pill", "Live", "live");
      else if (lastReply.interrupted) setPill("dash-last-pill", "Interrupted", "warn");
      else setPill("dash-last-pill", "Final", "ok");
    } else {
      setPill("dash-last-pill", "Muse", null);
    }

    // ---- Chat
    setText("chat-side-state", displayPhase(st));
    setText("chat-side-sub", chatSideSub(st));
    setPill("chat-pill", displayPhase(st), phaseTone(st));
    $("chat-empty-sub").textContent = (!muse.paired && !st.sim)
      ? "Pair your Muse in Settings to start a call. Muse's replies show here while it speaks."
      : "Press the dial or tap Start. Muse's replies show here while it speaks.";
    const tabChanged = lastRenderedTab !== st.tab;
    renderTranscript(st);
    if (tabChanged && st.tab === "chat") {
      const transcript = $("transcript");
      transcript.scrollTop = transcript.scrollHeight;
      chatFollow = true;
    }
    lastRenderedTab = st.tab;

    // ---- Faceplate
    setText("face-phase-text", displayPhase(st));
    setText("face-muse", st.sim ? "Simulated" : (muse.paired ? "Linked" : "Not paired"));
    setText("face-mic", audio.muted ? "Muted" : (mic.active ? "Live" : (mic.error ? "Error" : (st.sim ? "Simulated" : "Ready"))));
    let faceOut;
    if (st.sim) faceOut = "Simulator";
    else if (output.error || output.kind === "none" || output.text_only) faceOut = "Captions only";
    else faceOut = shortLabel(output.label);
    setText("face-out", faceOut);
    setText("face-net", net.online === null || net.online === undefined ? "Checking" : (net.online ? (net.usb ? "USB tether" : (net.iface || "Online")) : "Offline"));
    renderCaption(st);
    renderOverlays(st);
    ensureFocus();

    // ---- Settings: header
    setPill("settings-mode-pill", st.sim ? "Simulator" : "On device", st.sim ? "accent" : null);

    // Pairing card
    if (st.sim) setPill("set-pair-pill", "Simulator", "accent");
    else if (pairing.open) setPill("set-pair-pill", "Pairing open", "accent");
    else if (pairing.busy) setPill("set-pair-pill", "Opening…", "accent");
    else if (muse.paired) setPill("set-pair-pill", "Linked", "ok");
    else setPill("set-pair-pill", "Not paired", "warn");

    let pairDesc;
    if (st.sim) pairDesc = "Demo mode: pairing is simulated and no Muse account is needed.";
    else if (muse.problem) pairDesc = muse.problem;
    else if (muse.paired) pairDesc = "This Car Thing is linked to your Muse" + (muse.node_id ? " as " + muse.node_id : "") + ".";
    else pairDesc = "Pair this Car Thing with your Muse to make voice calls.";
    setText("set-pair-desc", pairDesc);

    $("pair-window").hidden = !pairing.open;
    setText("pair-ble-name", pairing.ble_name || "MuseGadget");
    const leftSecs = typeof pairing.seconds_left === "number" ? pairing.seconds_left : 0;
    setText("pair-countdown", fmtTimer(leftSecs) + " left");

    const noteText = pairing.error || pairing.last_message || "";
    const noteEl = $("set-pair-note");
    noteEl.hidden = !noteText;
    setText(noteEl, noteText);
    noteEl.classList.toggle("tone-error", !!pairing.error);
    noteEl.classList.toggle("tone-ok", !pairing.error && pairing.last_outcome === "paired");

    const pairBtn = $("pair-btn");
    pairBtn.hidden = st.sim;
    pairBtn.disabled = !!(pairing.open || pairing.busy);
    setText("pair-btn-text", pairing.open ? "Pairing open…" : (pairing.busy ? "Opening…" : (muse.paired ? "Pair again" : "Pair with Muse")));
    $("pair-refresh-btn").hidden = st.sim;
    $("pair-steps").hidden = st.sim || !!muse.paired;

    let tokenMsg = "";
    if (!st.sim) {
      if (!muse.available) {
        tokenMsg = muse.problem || "Muse SDK is not installed on this image.";
      } else if (muse.sdk_token_problem) {
        tokenMsg = "SDK token problem: " + muse.sdk_token_problem + ". Run musething-setup --sdk-token again.";
      } else if (!muse.sdk_token_present) {
        tokenMsg = "No SDK token yet. Over SSH run musething-setup --sdk-token 'mgst_…' with a token from gadgets.muse.ai, then tap Refresh status.";
      }
    }
    const tokenHint = $("token-hint");
    tokenHint.hidden = !tokenMsg;
    setText(tokenHint, tokenMsg);

    // Audio card
    if (st.sim) setPill("set-audio-pill", "Simulated", "accent");
    else if (audio.muted) setPill("set-audio-pill", "Muted", "warn");
    else if (mic.active) setPill("set-audio-pill", "Live", "live");
    else if (mic.error) setPill("set-audio-pill", "Error", "warn");
    else setPill("set-audio-pill", (mic.channels || 4) + " mics", null);

    const muteBtn = $("set-mute-btn");
    setText(muteBtn, audio.muted ? "Unmute" : "Mute");
    muteBtn.setAttribute("aria-pressed", audio.muted ? "true" : "false");
    let muteSub;
    if (mic.error) muteSub = mic.error.length > 52 ? mic.error.slice(0, 51) + "…" : mic.error;
    else if (audio.muted) muteSub = "Muted — Muse hears silence";
    else if (st.sim) muteSub = "Simulated microphone";
    else if (mic.active) muteSub = "Live — listening now";
    else muteSub = "Live — starts with a call";
    setText("set-mute-sub", muteSub);

    setText("set-gain-btn", fmtGain(settings.mic_gain_db));
    setText("set-gate-btn", fmtGate(settings.mic_threshold));
    const volReady = typeof output.volume === "number" && !!output.volume_class;
    for (const id of ["set-vol-down", "set-vol-up"]) {
      const btn = $(id);
      if (btn) btn.disabled = !volReady;
    }
    setText("set-vol-val", volReady ? output.volume + "%" : "—");
    let volSub;
    if (st.sim) volSub = "Captions only — no speaker in simulator";
    else if (output.offline_kind === "bluetooth") volSub = "Bluetooth offline — captions fallback";
    else if (output.offline_kind === "usb") volSub = "USB speaker offline — captions fallback";
    else if (!volReady) volSub = "Captions only — connect a speaker";
    else volSub = (output.volume_class === "bluetooth" ? "Bluetooth" : "USB / line") + " · saved for this output type";
    setText("set-vol-sub", volSub);
    const outBtn = $("set-out-btn");
    if (st.sim) {
      outBtn.disabled = true;
      setText(outBtn, "Simulator");
      setText("set-out-sub", "No speaker in demo");
    } else {
      outBtn.disabled = false;
      setText(outBtn, selectedOutputLabel(output, settings.output_device));
      setText("set-out-sub", outputSub(output, settings.output_device));
    }
    const test = output.test || {};
    const setTestBtn = $("set-test-btn");
    if (setTestBtn) {
      setTestBtn.disabled = !!test.active || !!c.active;
      setText(setTestBtn, test.active ? "Testing speaker…" : "Test speaker");
    }
    const testNote = $("set-out-test");
    if (testNote) {
      const showTest = !!(test.message && test.status !== "idle");
      testNote.hidden = !showTest;
      if (showTest) setText(testNote, test.message);
      testNote.classList.toggle("tone-error", test.status === "error");
      testNote.classList.toggle("tone-ok", test.status === "ok");
    }

    renderBluetooth(st);

    // Conversation card
    setPill("set-timeout-pill", fmtTimeout(settings.idle_timeout_s), null);
    setText("set-idle-btn", fmtTimeout(settings.idle_timeout_s));
    const wake = st.wake || {};
    const wakeOn = !!settings.wake_word_enabled;
    const wakeBtn = $("set-wake-btn");
    if (wakeBtn) {
      wakeBtn.setAttribute("aria-pressed", wakeOn ? "true" : "false");
      setText(wakeBtn, wakeOn ? "On" : "Off");
    }
    setText("set-wake-sens-btn", fmtWakeSensitivity(settings.wake_sensitivity));
    const wakeState = wake.state || (wakeOn ? "starting" : "off");
    let wakeNoteText = "";
    if (wakeOn) {
      if (wakeState === "listening") wakeNoteText = "Listening for “Hey Muse” on this device.";
      else if (wakeState === "muted") wakeNoteText = "Microphone is muted — unmute to use wake word.";
      else if (wakeState === "paused") wakeNoteText = "Wake word is paused during the call.";
      else if (wakeState === "starting") wakeNoteText = "Starting wake-word listening…";
      else if (wakeState === "unavailable") wakeNoteText = wake.problem || "Wake word is unavailable on this image.";
      else if (wakeState === "error") wakeNoteText = wake.problem || "Wake-word listening stopped.";
    }
    const wakeNote = $("set-wake-note");
    if (wakeNote) {
      wakeNote.hidden = !wakeNoteText;
      if (wakeNoteText) setText(wakeNote, wakeNoteText);
      wakeNote.classList.toggle("tone-error", wakeState === "unavailable" || wakeState === "error");
      wakeNote.classList.toggle("tone-ok", wakeState === "listening");
    }

    // Controls / hardware cards
    setText("set-input-note", st.sim
      ? "Simulator keys: ↑/↓ or ←/→ wheel · Space dial · 1–4 presets · M mute · Backspace back."
      : "Wheel and buttons are read by the daemon, so the browser never double-fires them.");
    setPill("set-hw-pill", sys.model || "Car Thing", null);
    setText("set-mic-device", st.sim
      ? "Simulated · 24 kHz"
      : (mic.device + " · " + mic.channels + "ch · " + Math.round((mic.rate || 16000) / 1000) + " kHz"));
    setText("set-net", networkDetail(net));
    setText("set-node", st.sim ? "demo-000001" : (muse.node_id || "—"));
    const inputDevices = (st.input && st.input.devices) || [];
    setText("set-inputs", st.sim
      ? "Keyboard simulation"
      : (inputDevices.length ? inputDevices.map((d) => d.name).join(", ") : "Waiting for gpio-keys and rotary"));
    setText("set-version", "v" + st.version + (sys.uptime_s ? " · up " + fmtUptime(sys.uptime_s) : ""));
    const build = buildSummary(sys.build);
    setText("set-build", build.detail && build.detail !== "No build time" ? build.title + " · " + build.detail : build.title);
    renderSetupHelp(st);

    updateTimer();
    updateClock();
  }

  function renderBluetooth(st) {
    const bt = st.bluetooth || {};
    const devices = bt.devices || [];
    const simulated = !!(st.sim || bt.simulated);
    const scanning = !!bt.scanning;
    const busy = !!bt.busy;
    const selectedOutput = (st.settings && st.settings.output_device) || "auto";
    const connectedCount = devices.filter((d) => d.connected).length;
    const callActive = !!(st.call && st.call.active);
    const test = (st.audio && st.audio.output && st.audio.output.test) || {};

    if (simulated) setPill("set-bt-pill", "Simulator", "accent");
    else if (scanning) setPill("set-bt-pill", "Scanning…", "accent");
    else if (busy) setPill("set-bt-pill", bt.action === "connect" ? "Connecting…" : (bt.action === "disconnect" ? "Disconnecting…" : (bt.action === "forget" ? "Forgetting…" : "Pairing…")), "accent");
    else if (bt.problem && !bt.available) setPill("set-bt-pill", "Unavailable", "warn");
    else if (connectedCount) setPill("set-bt-pill", "Connected", "ok");
    else if (devices.length) setPill("set-bt-pill", devices.length + (devices.length === 1 ? " found" : " found"), null);
    else setPill("set-bt-pill", "Not checked", null);

    let desc;
    if (simulated) desc = "Bluetooth audio is simulated in the demo. Captions stay on screen.";
    else if (bt.problem) desc = bt.problem;
    else if (devices.length) desc = "Pick a speaker to pair or connect. Muse plays replies there and keeps captions on screen.";
    else desc = "Pair a Bluetooth speaker or headphones for sound. Put it in pairing mode, then tap Scan. Captions stay on screen.";
    setText("set-bt-desc", desc);

    const noteText = simulated
      ? ""
      : (bt.error || bt.last_message || (scanning ? "Scanning for nearby speakers. This takes about 8 seconds." : ""));
    const note = $("set-bt-note");
    note.hidden = !noteText;
    setText(note, noteText);
    note.classList.toggle("tone-error", !!bt.error);
    note.classList.toggle("tone-ok", !bt.error && !scanning && !busy && !!bt.last_message);

    const scanBtn = $("bt-scan-btn");
    scanBtn.disabled = simulated || (busy && !scanning) || callActive;
    setText("bt-scan-text", scanning ? "Stop scan" : (busy ? "Bluetooth busy…" : (devices.length ? "Scan again" : "Scan for speakers")));

    const other = $("set-bt-other");
    const otherCount = Number(bt.other_paired) || 0;
    if (other) {
      other.hidden = simulated || otherCount <= 0;
      if (otherCount > 0) {
        setText(other, "Found " + otherCount + " paired non-speaker device" + (otherCount === 1 ? "" : "s") + ". It may be phone audio, not a speaker. This list shows speakers and headphones only.");
      }
    }

    const empty = $("set-bt-empty");
    if (simulated) {
      empty.hidden = false;
      setText(empty, "No Bluetooth speaker in the simulator. On device, scan here to pair a speaker.");
    } else if (!devices.length) {
      empty.hidden = false;
      setText(empty, scanning
        ? "Scanning for nearby speakers… Tap Stop scan to finish early."
        : "No Bluetooth audio devices yet. Put your speaker in pairing mode, then tap Scan.");
    } else {
      empty.hidden = true;
    }

    if (forgetConfirmMac && (simulated || scanning || busy || callActive || !devices.some((d) => d.mac === forgetConfirmMac))) {
      clearForgetConfirm();
    }
    const list = $("bt-list");
    const sig = JSON.stringify({
      simulated, scanning, busy, selectedOutput, callActive, testActive: !!test.active,
      action: bt.action, pending: bt.pending_mac, confirmForget: forgetConfirmMac,
      other: otherCount,
      devices: devices.map((d) => [d.mac, d.name, d.paired, d.connected, d.id]),
    });
    if (sig === lastBluetoothSig) return;
    lastBluetoothSig = sig;
    list.hidden = !devices.length;
    const fragment = document.createDocumentFragment();
    for (const dev of devices) {
      const pending = busy && bt.pending_mac === dev.mac;
      const pendingConnect = pending && bt.action === "connect";
      const pendingDisconnect = pending && bt.action === "disconnect";
      const pendingForget = pending && bt.action === "forget";
      const row = document.createElement("div");
      row.className = "bt-device";
      row.dataset.mac = dev.mac || "";

      const info = document.createElement("div");
      info.className = "bt-device-info";
      const name = document.createElement("span");
      name.className = "bt-device-name";
      name.textContent = dev.name || "Bluetooth speaker";
      const state = document.createElement("span");
      state.className = "bt-device-state";
      if (pendingConnect) state.textContent = "Connecting…";
      else if (pendingDisconnect) state.textContent = "Disconnecting…";
      else if (pendingForget) state.textContent = "Forgetting…";
      else if (dev.connected) state.textContent = dev.id === selectedOutput ? "Connected · in use" : "Connected";
      else if (dev.paired) state.textContent = "Paired · not connected";
      else state.textContent = "Found · ready to pair";
      info.appendChild(name);
      info.appendChild(state);

      const actions = document.createElement("div");
      actions.className = "bt-actions";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "bt-use-btn" + (dev.connected && dev.id === selectedOutput ? " is-current" : "");
      button.dataset.action = "connect-bluetooth";
      button.dataset.mac = dev.mac || "";
      button.dataset.focusId = "bt-use:" + (dev.mac || "");
      if (pendingConnect) button.textContent = "Connecting…";
      else if (pendingDisconnect) button.textContent = "Disconnecting…";
      else if (pendingForget) button.textContent = "Forgetting…";
      else if (dev.connected && dev.id === selectedOutput) button.textContent = "In use";
      else if (dev.connected) button.textContent = "Use";
      else if (dev.paired) button.textContent = "Connect";
      else button.textContent = "Pair & use";
      button.disabled = simulated || busy || scanning || callActive || pendingForget || (dev.connected && dev.id === selectedOutput);
      button.setAttribute("aria-label", button.textContent + " " + (dev.name || "Bluetooth speaker"));
      actions.appendChild(button);

      if (dev.connected && dev.id === selectedOutput) {
        const testBtn = document.createElement("button");
        testBtn.type = "button";
        testBtn.className = "bt-use-btn bt-test-btn";
        testBtn.textContent = test.active ? "Testing…" : "Test";
        testBtn.dataset.action = "test-speaker";
        testBtn.dataset.focusId = "bt-test:" + (dev.mac || "");
        testBtn.disabled = simulated || busy || scanning || callActive || !!test.active;
        testBtn.setAttribute("aria-label", "Test speaker " + (dev.name || "Bluetooth speaker"));
        actions.appendChild(testBtn);
      }
      if (dev.connected) {
        const discBtn = document.createElement("button");
        discBtn.type = "button";
        discBtn.className = "bt-use-btn bt-disconnect-btn";
        discBtn.textContent = pendingDisconnect ? "Disconnecting…" : "Disconnect";
        discBtn.dataset.action = "disconnect-bluetooth";
        discBtn.dataset.mac = dev.mac || "";
        discBtn.dataset.focusId = "bt-disconnect:" + (dev.mac || "");
        discBtn.disabled = simulated || busy || scanning || callActive || pendingForget;
        discBtn.setAttribute("aria-label", "Disconnect " + (dev.name || "Bluetooth speaker"));
        actions.appendChild(discBtn);
      }
      if (dev.paired) {
        const forgetBtn = document.createElement("button");
        forgetBtn.type = "button";
        const confirming = forgetConfirmMac === dev.mac;
        forgetBtn.className = "bt-use-btn bt-forget-btn" + (confirming ? " is-confirming" : "");
        forgetBtn.textContent = pendingForget ? "Forgetting…" : (confirming ? "Confirm forget" : "Forget");
        forgetBtn.dataset.action = "forget-bluetooth";
        forgetBtn.dataset.mac = dev.mac || "";
        forgetBtn.dataset.focusId = "bt-forget:" + (dev.mac || "");
        forgetBtn.disabled = simulated || busy || scanning || callActive;
        forgetBtn.setAttribute("aria-label", (confirming ? "Confirm forget " : "Forget ") + (dev.name || "Bluetooth speaker"));
        actions.appendChild(forgetBtn);
      }

      row.appendChild(info);
      row.appendChild(actions);
      fragment.appendChild(row);
    }
    list.replaceChildren(fragment);
  }

  function buildSummary(build) {
    const info = build || {};
    const tag = info.tag || (info.source === "github-actions" ? "GitHub build" : "Local build");
    const commit = info.commit ? String(info.commit).slice(0, 8) : null;
    const built = info.built_at ? String(info.built_at).replace("T", " ").replace(/\.\d+Z$/, "Z") : null;
    return {
      title: [tag, commit].filter(Boolean).join(" · "),
      detail: [built ? "built " + built : null, info.workflow_run_url ? "GitHub Actions" : null].filter(Boolean).join(" · ") || "No build time",
    };
  }

  function fmtUptime(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    if (s < 60) return s + " s";
    const m = Math.floor(s / 60);
    if (m < 60) return m + " min";
    const h = Math.floor(m / 60);
    return h + " h " + (m % 60) + " min";
  }

  function renderTranscript(st) {
    const items = st.transcript || [];
    let sig = "";
    for (const entry of items) {
      sig += entry.id + ":" + (entry.final ? 1 : 0) + ":" + (entry.interrupted ? 1 : 0) + ":" + entry.text + "\u0001";
    }
    const list = $("transcript-list");
    const transcript = $("transcript");
    if (sig === lastTranscriptSig) return;
    const changed = lastTranscriptSig !== "";
    const nearBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 48;
    lastTranscriptSig = sig;

    const fragment = document.createDocumentFragment();
    for (const entry of items) {
      if (entry.role === "system") {
        const row = document.createElement("div");
        row.className = "msg-system";
        const span = document.createElement("span");
        span.textContent = entry.text;
        row.appendChild(span);
        fragment.appendChild(row);
        continue;
      }
      const row = document.createElement("div");
      row.className = "msg" + (entry.final ? "" : " partial");
      const avatar = document.createElement("span");
      avatar.className = "msg-avatar";
      const body = document.createElement("div");
      body.className = "msg-body";
      const text = document.createElement("p");
      text.className = "msg-text";
      text.textContent = entry.text;
      body.appendChild(text);
      if (entry.interrupted) {
        const tag = document.createElement("span");
        tag.className = "msg-tag";
        tag.textContent = "interrupted";
        body.appendChild(tag);
      }
      row.appendChild(avatar);
      row.appendChild(body);
      fragment.appendChild(row);
    }
    list.replaceChildren(fragment);
    $("chat-empty").hidden = items.length > 0;
    if (st.tab === "chat" && ((chatFollow && changed) || (changed && nearBottom))) {
      transcript.scrollTop = transcript.scrollHeight;
    }
  }

  function renderCaption(st) {
    const caption = st.caption;
    if (!caption) return;
    const faceCaption = $("avatar-caption");
    if (faceCaption) {
      setText(faceCaption, caption.text || "");
      faceCaption.dataset.live = caption.live ? "true" : "false";
      faceCaption.dataset.hint = caption.hint ? "true" : "false";
      faceCaption.dataset.error = caption.source === "error" ? "true" : "false";
      faceCaption.scrollTop = faceCaption.scrollHeight;
    }
    const ambientCaption = $("ambient-caption");
    if (ambientCaption) {
      setText(ambientCaption, (caption && caption.text) ? caption.text : "Press any button to wake.");
    }
    const tag = $("face-caption-tag");
    if (tag) {
      let tagText = "";
      let tone = "";
      if (caption.source === "error") { tagText = "Error"; tone = "warn"; }
      else if (caption.interrupted) { tagText = "Interrupted"; tone = "warn"; }
      else if (caption.live) { tagText = "Live"; tone = "live"; }
      tag.hidden = !tagText;
      setText(tag, tagText);
      if (tone) tag.dataset.tone = tone; else delete tag.dataset.tone;
    }
    const showHome = caption.source === "muse" && !!(caption.text || "").trim();
    const heroSub = $("hero-sub");
    const homeCaption = $("hero-caption");
    if (heroSub) heroSub.hidden = showHome;
    if (homeCaption) {
      homeCaption.hidden = !showHome;
      if (showHome) {
        setText(homeCaption, caption.text || "");
        homeCaption.dataset.live = caption.live ? "true" : "false";
        homeCaption.scrollTop = homeCaption.scrollHeight;
      }
    }
  }

  // ------------------------------------------------------------------
  // Live meter, clock, timer
  // ------------------------------------------------------------------
  function applyLevel(level) {
    const value = clamp(Number(level) || 0, 0, 1);
    app.style.setProperty("--level", value.toFixed(3));
  }

  function applyMeter(msg) {
    const level = clamp(Number(msg.level) || 0, 0, 1);
    applyLevel(level);
    if (!state) return;
    const micState = state.audio.mic;
    micState.level = level;
    if (typeof msg.dbfs === "number") micState.dbfs = msg.dbfs;
    if (typeof msg.active === "boolean") micState.active = msg.active;
    if (typeof msg.error === "string" || msg.error === null) micState.error = msg.error;
    setText("dash-mic-db", fmtDb(msg.muted ? -90 : msg.dbfs));
  }

  function updateTimer() {
    if (!state) return;
    const c = state.call;
    let text = "--:--";
    if (c.active && typeof c.started_at === "number") {
      text = fmtTimer(Date.now() / 1000 - c.started_at);
    } else if (typeof c.started_at === "number" && typeof c.ended_at === "number") {
      text = fmtTimer(c.ended_at - c.started_at);
    }
    setText("now-timer", text);
  }

  function updateClock() {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const text = hh + ":" + mm;
    setText("clock", text);
    setText("face-clock", text);
    setText("ambient-clock", text);
    let dateText;
    try {
      dateText = now.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
    } catch (err) {
      dateText = now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0");
    }
    setText("face-date", dateText);
    setText("ambient-date", dateText);
    updateTimer();
  }

  // ------------------------------------------------------------------
  // Network calls
  // ------------------------------------------------------------------
  // Serialize simulator and UI requests so key down/up and focus updates
  // reach the daemon in the same order the user made them.
  let postQueue = Promise.resolve();
  function post(path, body) {
    const run = async () => {
      try {
        const response = await fetch(path, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body || {}),
        });
        let data = {};
        try { data = await response.json(); } catch (err) { data = {}; }
        if (!response.ok || data.ok === false) {
          toast(data.error || ("Request failed (" + response.status + ")."), "error");
          return null;
        }
        return data;
      } catch (err) {
        toast("The Muse Thing daemon is not reachable.", "error");
        return null;
      }
    };
    const result = postQueue.then(run, run);
    postQueue = result.then(() => null, () => null);
    return result;
  }

  function toast(message, level) {
    const el = $("toast");
    if (!el) return;
    const text = String(message || "").trim();
    if (!text) return;
    el.textContent = text;
    el.className = level ? "tone-" + level : "";
    el.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, level === "error" ? 6000 : 3800);
  }

  function toggleSetting(key) {
    if (!state) return;
    post("/api/action", { action: "set_setting", key: key, value: !state.settings[key] });
  }

  function cycleSetting(key) {
    if (!state) return;
    let values;
    if (key === "output_device") {
      values = ["auto", "none"].concat((state.audio.output.devices || []).map((device) => device.id));
    } else {
      values = (state.choices && state.choices[key]) || [];
    }
    if (!values.length) return;
    const current = state.settings[key];
    let index = values.findIndex((value) => (typeof value === "number"
      ? Number(value) === Number(current)
      : String(value) === String(current)));
    const next = values[(index + 1) % values.length];
    post("/api/action", { action: "set_setting", key: key, value: next });
  }

  function adjustVolume(delta) {
    if (!state) return;
    const output = (state.audio && state.audio.output) || {};
    if (typeof output.volume !== "number" || !output.volume_class) {
      toast("Captions only — connect a speaker to change the volume.", "info");
      return;
    }
    const step = Number(delta) || 0;
    const next = clamp(Math.round((output.volume + step * 10) / 10) * 10, 0, 100);
    if (next === output.volume) return;
    post("/api/action", { action: "set_setting", key: "output_volume", value: next });
  }

  async function runAction(action, button) {
    if (action === "set-tab") {
      await post("/api/action", { action: "set_tab", tab: button.dataset.tab });
    } else if (action === "toggle-setting") {
      toggleSetting(button.dataset.key);
    } else if (action === "cycle-setting") {
      cycleSetting(button.dataset.key);
    } else if (action === "toggle-call") {
      await post("/api/action", { action: "toggle_call" });
    } else if (action === "toggle-mute") {
      await post("/api/action", { action: "toggle_mute" });
    } else if (action === "refresh") {
      await post("/api/action", { action: "refresh" });
    } else if (action === "pair") {
      if (!state || state.pairing.open || state.pairing.busy) return;
      await post("/api/action", { action: "start_pairing", force: !!state.muse.paired });
    } else if (action === "scan-bluetooth") {
      if (!state || state.sim) return;
      const scanning = !!(state.bluetooth && state.bluetooth.scanning);
      await post("/api/action", { action: scanning ? "stop_bluetooth_scan" : "scan_bluetooth" });
    } else if (action === "forget-bluetooth") {
      const mac = button.dataset.mac;
      if (!state || state.sim || !mac) return;
      if (forgetConfirmMac !== mac) {
        clearForgetConfirm();
        forgetConfirmMac = mac;
        forgetConfirmTimer = setTimeout(() => {
          clearForgetConfirm();
          lastBluetoothSig = "";
          if (state) renderBluetooth(state);
        }, 3500);
        lastBluetoothSig = "";
        renderBluetooth(state);
        toast("Tap Confirm forget to remove this speaker.", "info");
        return;
      }
      clearForgetConfirm();
      await post("/api/action", { action: "forget_bluetooth", mac: mac });
    } else if (action === "connect-bluetooth") {
      const mac = button.dataset.mac;
      if (!state || state.sim || !mac) return;
      await post("/api/action", { action: "connect_bluetooth", mac: mac });
    } else if (action === "open-overlay") {
      const overlay = button.dataset.overlay;
      if (!overlay) return;
      await post("/api/action", { action: "open_overlay", overlay: overlay });
    } else if (action === "close-overlay") {
      await post("/api/action", { action: "close_overlay" });
    } else if (action === "choose-output") {
      const output = button.dataset.output;
      if (!output) return;
      await post("/api/action", { action: "set_setting", key: "output_device", value: output });
    } else if (action === "step-volume") {
      adjustVolume(Number(button.dataset.delta) || 0);
    } else if (action === "test-speaker") {
      await post("/api/action", { action: "test_speaker" });
    } else if (action === "disconnect-bluetooth") {
      const mac = button.dataset.mac;
      if (!state || state.sim || !mac) return;
      await post("/api/action", { action: "disconnect_bluetooth", mac: mac });
    } else if (action === "refresh-devices") {
      await post("/api/action", { action: "refresh_devices" });
    } else if (action === "legend-tab") {
      const tab = button.dataset.legendTab;
      if (tab && tab !== legendTab) {
        legendTab = tab;
        renderLegend();
        const panel = document.querySelector('[data-legend-panel="' + tab + '"]');
        if (panel) panel.scrollTop = 0;
      }
    } else if (action === "setup-start") {
      const step = button.dataset.step;
      const payload = { action: "setup_start" };
      if (step) payload.step = step;
      await post("/api/action", payload);
    } else if (action === "setup-next") {
      await post("/api/action", { action: "setup_next" });
    } else if (action === "setup-prev") {
      await post("/api/action", { action: "setup_prev" });
    } else if (action === "setup-skip") {
      await post("/api/action", { action: "setup_skip" });
    } else if (action === "setup-finish") {
      await post("/api/action", { action: "setup_finish" });
    }
  }

  // ------------------------------------------------------------------
  // Overlays and focus: Settings controls and dialog rows can be focused
  // with the wheel and activated with the Dial.  Touch sets focus too.
  // ------------------------------------------------------------------
  function renderOverlays(st) {
    const ui = st.ui || {};
    const ov = ui.overlay || null;
    const layer = $("overlay-layer");
    if (!layer) return;
    layer.hidden = !ov;
    if (ov) app.dataset.overlay = ov;
    else delete app.dataset.overlay;
    document.querySelectorAll("[data-overlay-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.overlayPanel !== ov;
    });
    if (ov !== lastOverlaySeen) {
      if (ov === "legend") legendTab = "buttons";
      lastOverlaySeen = ov;
    }
    if (!ov) return;

    const audio = st.audio || {};
    const settings = st.settings || {};
    const output = audio.output || {};
    const talkLabel = st.call.active ? (st.call.starting ? "Cancel" : "End conversation") : "Start conversation";

    if (ov === "quick-settings") {
      setText("qs-mute-text", audio.muted ? "Unmute" : "Mute");
      const volReady = typeof output.volume === "number" && !!output.volume_class;
      for (const id of ["qs-vol-down", "qs-vol-up"]) {
        const btn = $(id);
        if (btn) btn.disabled = !volReady;
      }
      setText("qs-vol-val", volReady ? output.volume + "%" : "—");
      let qsVolNote;
      if (st.sim) qsVolNote = "Captions only · simulator";
      else if (!volReady) qsVolNote = "Captions only · connect a speaker";
      else qsVolNote = output.volume_class === "bluetooth" ? "Bluetooth" : "USB / line";
      setText("qs-volume-note", qsVolNote);
      const qsOut = $("qs-output");
      qsOut.disabled = !!st.sim;
      setText("qs-output-text", st.sim ? "Simulator" : selectedOutputLabel(output, settings.output_device));
    } else if (ov === "quick-actions") {
      setText("qa-call-text", talkLabel);
      setText("qa-mute-text", audio.muted ? "Unmute microphone" : "Mute microphone");
      const bt = st.bluetooth || {};
      const test = output.test || {};
      const qaTest = $("qa-test");
      if (qaTest) {
        qaTest.disabled = !!test.active || !!st.call.active;
        setText("qa-test-text", test.active ? "Testing speaker…" : "Test speaker");
      }
      const scanBtn = $("qa-scan");
      scanBtn.disabled = !!st.sim || (!!bt.busy && !bt.scanning) || !!(st.call && st.call.active);
      setText("qa-scan-text", bt.scanning ? "Stop scan" : (bt.busy ? "Bluetooth busy…" : "Scan for speakers"));
    } else if (ov === "output") {
      renderOutputPicker(st);
    } else if (ov === "diagnostics") {
      renderDiagnostics(st);
    } else if (ov === "legend") {
      renderLegend();
    } else if (ov === "setup") {
      renderSetup(st);
    }
  }

  function renderDiagnostics(st) {
    const sys = st.system || {};
    const audio = st.audio || {};
    const mic = audio.mic || {};
    const output = audio.output || {};
    const bt = st.bluetooth || {};
    const net = st.network || {};
    const muse = st.muse || {};
    const input = st.input || {};
    const test = output.test || {};
    setText("diag-mode", st.sim ? "Simulator" : "On device");
    setText("diag-version", "v" + st.version + (sys.uptime_s ? " · up " + fmtUptime(sys.uptime_s) : ""));
    const build = buildSummary(sys.build);
    setText("diag-build", build.title);
    setText("diag-build-state", build.detail);
    setText("diag-sys", [sys.model || "Car Thing", typeof sys.temp_c === "number" ? Math.round(sys.temp_c) + "°C" : null, typeof sys.mem_used_pct === "number" ? Math.round(sys.mem_used_pct) + "% mem" : null].filter(Boolean).join(" · "));
    setText("diag-kernel", (sys.kernel ? "Linux " + sys.kernel : "Kernel unknown") + (sys.python ? " · Python " + sys.python : ""));
    setText("diag-mic", st.sim ? "Simulated microphone" : [mic.kind || "mic", mic.device || "—"].join(" · "));
    setText("diag-mic-state", (mic.available ? "Available" : "Unavailable") + (audio.muted ? " · muted" : "") + (mic.error ? " · " + mic.error : ""));
    setText("diag-out", st.sim ? "No speaker (simulator)" : (output.label || output.resolved || "Captions only"));
    setText("diag-out-state", ["Selected: " + ((st.settings && st.settings.output_device) || "auto"), output.volume_class ? "volume " + output.volume + "%" : "captions only", test.status && test.status !== "idle" ? "test " + test.status : null].filter(Boolean).join(" · "));
    const btDevices = bt.devices || [];
    const simulatedBt = !!(bt.simulated || st.sim);
    setText("diag-bt", simulatedBt ? "Simulator" : (bt.available ? btDevices.length + " audio device" + (btDevices.length === 1 ? "" : "s") : "Unavailable"));
    const btDetails = [bt.problem || null, bt.scanning ? "scanning" : null, bt.busy ? "busy: " + (bt.action || "working") : null, (Number(bt.other_paired) || 0) > 0 ? (Number(bt.other_paired) || 0) + " paired non-speaker device(s)" : null, bt.last_message || null].filter(Boolean).join(" · ");
    setText("diag-bt-state", btDetails || (simulatedBt ? "Simulated Bluetooth" : (bt.available ? "Ready" : "Unavailable")));
    setText("diag-net", networkDetail(net));
    setText("diag-net-state", net.online === null || net.online === undefined ? "Checking" : (net.online ? "Online" : "Offline") + (net.usb ? " · USB tether" : (net.iface ? " · " + net.iface : "")));
    setText("diag-muse", st.sim ? "Simulated backend" : (muse.available === false ? "Unavailable" : (muse.paired ? "Paired" : "Not paired")));
    setText("diag-muse-state", [muse.problem || null, muse.node_id || null, muse.sdk_token_present === false ? "no SDK token" : null, muse.sdk_version ? "SDK " + muse.sdk_version : null].filter(Boolean).join(" · ") || "Muse status ready");
    const wake = st.wake || {};
    const wakeState = wake.state || "off";
    const wakeNames = { off: "Off", starting: "Starting", listening: "Hey Muse", muted: "Muted", paused: "Paused", unavailable: "Unavailable", error: "Error" };
    setText("diag-wake", wakeNames[wakeState] || "Off");
    const wakeDetail = wakeState === "off"
      ? "Enable in Settings → Conversation"
      : [wake.problem || null, wakeState === "muted" ? "unmute the microphone" : null, "sensitivity " + fmtWakeSensitivity(wake.sensitivity), typeof wake.speech_timeout_s === "number" ? wake.speech_timeout_s + " s no-speech stop" : null].filter(Boolean).join(" · ");
    setText("diag-wake-state", wakeDetail);
    const devices = input.devices || [];
    setText("diag-input", input.mode === "sim" ? "Keyboard simulation" : (devices.length ? devices.map((d) => d.name).join(", ") : "No input devices found"));
    setText("diag-input-state", [input.held && input.held.length ? "held: " + input.held.join(", ") : null, input.last_gesture ? input.last_gesture.key + " " + input.last_gesture.gesture : null].filter(Boolean).join(" · ") || "No recent gesture");
  }

  function renderLegend() {
    document.querySelectorAll(".legend-tab").forEach((btn) => {
      const active = btn.dataset.legendTab === legendTab;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll("[data-legend-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.legendPanel !== legendTab;
    });
  }

  function renderSetupHelp(st) {
    const ob = st.onboarding || {};
    const total = ob.total_steps || 6;
    const index = typeof ob.step_index === "number" ? ob.step_index : 0;
    if (ob.active) setPill("setup-pill", "Step " + (index + 1) + " of " + total, "accent");
    else if (ob.complete) setPill("setup-pill", "Complete", "ok");
    else setPill("setup-pill", "Not started", null);
    setText("setup-desc", ob.complete
      ? "Setup is complete. Run the guide again, or replay the control tour."
      : "Run the guided setup for network, Muse pairing, speaker, and controls.");
  }

  function renderSetup(st) {
    const ob = st.onboarding || {};
    const steps = ["welcome", "network", "token", "pairing", "speaker", "tour"];
    const step = steps.indexOf(ob.step) >= 0 ? ob.step : "welcome";
    const index = steps.indexOf(step);
    const titles = {
      welcome: "Welcome to Muse Thing",
      network: "Power and network",
      token: "Muse SDK token",
      pairing: "Pair with Muse",
      speaker: "Speaker setup",
      tour: "Control tour",
    };
    const primaryLabels = {
      welcome: "Start setup",
      network: "Continue",
      token: "Continue",
      pairing: "Continue",
      speaker: "Continue",
      tour: "Finish setup",
    };
    const skipLabels = {
      welcome: "I'll explore first",
      network: "Skip this step",
      token: "Skip this step",
      pairing: "Skip this step",
      speaker: "Skip this step",
      tour: "Skip tour",
    };
    setText("setup-eyebrow", "SETUP GUIDE · STEP " + (index + 1) + " OF " + steps.length);
    setText("setup-title", titles[step]);
    setText("setup-primary", primaryLabels[step]);
    setText("setup-skip", skipLabels[step]);
    const fill = $("setup-progress-fill");
    if (fill) fill.style.width = Math.round(((index + 1) / steps.length) * 100) + "%";
    document.querySelectorAll("[data-setup-step]").forEach((section) => {
      section.hidden = section.dataset.setupStep !== step;
    });
    $("setup-prev").hidden = index === 0;

    const mus = st.muse || {};
    const pairing = st.pairing || {};
    const net = st.network || {};
    const audio = st.audio || {};
    const output = audio.output || {};
    const bt = st.bluetooth || {};
    const showRefresh = step === "token" || step === "pairing";
    $("setup-refresh").hidden = !showRefresh;

    const pairBtn = $("setup-pair-btn");
    const showPair = step === "pairing" && !st.sim;
    pairBtn.hidden = !showPair;
    if (showPair) {
      pairBtn.disabled = !!(pairing.open || pairing.busy);
      setText(pairBtn, pairing.open ? "Pairing open…" : (pairing.busy ? "Opening…" : (mus.paired ? "Pair again" : "Pair with Muse")));
    }

    const scanBtn = $("setup-scan-btn");
    const showScan = step === "speaker" && !st.sim;
    scanBtn.hidden = !showScan;
    if (showScan) {
      scanBtn.disabled = !!(bt.busy && !bt.scanning) || !!(st.call && st.call.active);
      setText(scanBtn, bt.scanning ? "Stop scan" : (bt.busy ? "Bluetooth busy…" : "Scan for speakers"));
    }

    if (step === "network") {
      const chip = networkChip(net);
      setText("setup-net-state", chip[0]);
      setText("setup-net-iface", net.iface || (net.usb ? "USB tether" : "—"));
      setText("setup-net-ip", net.ip || net.usb_ip || (net.online ? "Connected" : "No address"));
      if (st.sim) {
        setText("setup-network-desc", "Simulator mode. Network status is simulated so you can practice the setup steps.");
        setText("setup-network-note", "On the real device, the single USB-C port carries power, USB networking, or USB host devices.");
      } else {
        setText("setup-network-desc", net.online
          ? "Network is online. Muse calls can connect."
          : "Network is offline. You can finish setup now and fix the network later.");
        setText("setup-network-note", "Device mode shares USB networking for SSH and Muse. Host mode can use a USB DAC or USB Ethernet, but USB SSH stops.");
      }
    } else if (step === "token") {
      let desc;
      let status;
      if (st.sim) {
        desc = "Simulator mode uses the demo Muse backend. No SDK token is needed.";
        status = "Simulator token is ready.";
      } else if (!mus.available) {
        desc = "Muse SDK is not installed on this image.";
        status = mus.problem || "Muse SDK is not available.";
      } else if (mus.sdk_token_problem) {
        desc = "The saved SDK token has a problem.";
        status = "SDK token problem: " + mus.sdk_token_problem + ". Run musething-setup --sdk-token again.";
      } else if (!mus.sdk_token_present) {
        desc = "No SDK token yet. Add it over SSH or UART.";
        status = "No SDK token yet. Run the command below, then tap Refresh status.";
      } else {
        desc = "SDK token is ready. Continue to pair your Muse.";
        status = "SDK token is present.";
      }
      setText("setup-token-desc", desc);
      setText("setup-token-status", status);
    } else if (step === "pairing") {
      let desc;
      let note;
      let windowOpen = false;
      if (st.sim) {
        desc = "Simulator mode is already paired with a demo Muse. No Bluetooth pairing is needed.";
        note = "Simulator pairing is simulated.";
      } else if (mus.paired) {
        desc = "This device is paired with your Muse" + (mus.node_id ? " as " + mus.node_id : "") + ".";
        note = pairing.error || pairing.last_message || "Muse is paired. Continue to speaker setup.";
        windowOpen = !!pairing.open;
      } else if (pairing.open) {
        desc = "Pairing window is open. Finish in the Muse app.";
        note = "Choose the Bluetooth name above in the Muse app.";
        windowOpen = true;
      } else if (pairing.busy) {
        desc = "Opening the pairing window…";
        note = "";
      } else {
        desc = "Not paired yet. Open Developer mode in the Muse app, then tap Pair with Muse.";
        note = pairing.error || pairing.last_message || mus.problem || "";
      }
      setText("setup-pair-desc", desc);
      const noteEl = $("setup-pair-note");
      noteEl.hidden = !note;
      setText(noteEl, note || "");
      const win = $("setup-pair-window");
      win.hidden = !windowOpen;
      setText("setup-pair-ble-name", pairing.ble_name || "MuseGadget");
      const leftSecs = typeof pairing.seconds_left === "number" ? pairing.seconds_left : 0;
      setText("setup-pair-countdown", fmtTimer(leftSecs) + " left");
    } else if (step === "speaker") {
      let outState;
      let btState;
      let btDesc;
      if (st.sim) {
        outState = "Simulator · captions";
        btState = "Simulator";
        btDesc = "Simulator mode has no speaker. Replies show as captions. On the real device, scan for a Bluetooth speaker or connect a USB DAC.";
      } else {
        if (output.error) outState = "Captions (speaker failed)";
        else if (output.kind === "bluetooth" && output.connected === false) outState = "Captions · Bluetooth offline";
        else if (output.kind === "none" || output.text_only) outState = "Captions only";
        else outState = shortLabel(output.label || output.resolved || "Speaker");
        const devices = bt.devices || [];
        if (!bt.available) btState = "Unavailable";
        else if (bt.scanning) btState = "Scanning…";
        else if (bt.busy) btState = bt.action === "connect" ? "Connecting…" : "Pairing…";
        else btState = devices.length + " found";
        btDesc = bt.problem || (bt.scanning
          ? "Scanning for nearby speakers. This takes about 8 seconds."
          : (devices.length
            ? "Choose a speaker later in Settings → Bluetooth speaker."
            : "No Bluetooth speakers yet. Put your speaker in pairing mode and tap Scan."));
      }
      setText("setup-out-state", outState);
      setText("setup-bt-state", btState);
      setText("setup-bt-desc", btDesc);
    }
  }

  function renderOutputPicker(st) {
    const settings = st.settings || {};
    const output = (st.audio && st.audio.output) || {};
    const bt = st.bluetooth || {};
    const test = output.test || {};
    const selected = settings.output_device || "auto";
    const busy = !!bt.busy;
    const scanning = !!bt.scanning;
    const callActive = !!(st.call && st.call.active);
    const mark = (btn, stateId, active) => {
      if (btn) {
        btn.classList.toggle("is-current", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      }
      setText(stateId, active ? "✓ In use" : "Select");
    };
    mark($("out-auto"), "out-auto-state", selected === "auto");
    mark($("out-none"), "out-none-state", selected === "none");

    const devices = (output.devices || []).filter((dev) => dev && dev.id).map((dev) => Object.assign({}, dev));
    if (selected.startsWith("bt:") && !devices.some((dev) => dev.id === selected)) {
      devices.push({
        id: selected,
        kind: "bluetooth",
        mac: selected.slice(3),
        label: "Bluetooth speaker (" + selected.slice(3) + ")",
        paired: false,
        connected: false,
      });
    }
    const sig = JSON.stringify({
      sim: !!st.sim,
      selected,
      busy, scanning, action: bt.action, pending: bt.pending_mac,
      callActive,
      devices: devices.map((dev) => [
        dev.id, dev.label, dev.kind, dev.mac || "", dev.connected !== false,
        dev.connected, dev.paired,
      ]),
    });
    if (sig !== lastOutputSig) {
      lastOutputSig = sig;
      const host = $("out-devices");
      if (host) {
        const fragment = document.createDocumentFragment();
        for (const dev of devices) {
          const isBt = dev.kind === "bluetooth";
          const connected = dev.connected !== false;
          const isSelected = dev.id === selected;
          const pending = busy && bt.pending_mac === dev.mac;
          const pendingConnect = pending && bt.action === "connect";
          const pendingDisconnect = pending && bt.action === "disconnect";
          let labelText = String(dev.label || dev.id);
          if (isBt) labelText = labelText.replace(/\s*\(Bluetooth\)\s*$/, "");
          else labelText = labelText.replace(/\s*\((?:plughw:[^)]*)\)\s*$/, "");
          const mac = String(dev.mac || "");
          const macTail = mac ? "…" + mac.slice(-5) : "";
          let stateText;
          if (pendingConnect) stateText = "Connecting…";
          else if (pendingDisconnect) stateText = "Disconnecting…";
          else if (connected) stateText = "Connected";
          else if (dev.paired) stateText = "Paired · not connected";
          else stateText = "Offline";

          const btn = document.createElement("button");
          btn.type = "button";
          btn.id = "out-dev-" + String(dev.id).replace(/[^A-Za-z0-9_-]/g, "-");
          btn.className = "overlay-row";
          if (isSelected && connected) btn.classList.add("is-current");
          if (isSelected && !connected) btn.classList.add("is-offline");
          btn.dataset.action = "choose-output";
          btn.dataset.output = dev.id;
          btn.dataset.focusId = "out-dev:" + dev.id;
          btn.disabled = !!st.sim || (isBt && (busy || scanning || callActive));
          btn.setAttribute("aria-pressed", isSelected && connected ? "true" : "false");

          const label = document.createElement("span");
          const strong = document.createElement("b");
          strong.textContent = labelText || "Speaker";
          strong.title = String(dev.label || dev.id);
          const small = document.createElement("small");
          if (isBt) {
            small.textContent = "Bluetooth · " + (macTail ? "MAC " + macTail + " · " : "") + stateText;
          } else {
            small.textContent = String(dev.id) + (stateText === "Connected" ? " · USB / ALSA" : " · " + stateText);
          }
          label.appendChild(strong);
          label.appendChild(small);
          const stateLabel = document.createElement("em");
          if (pendingConnect) stateLabel.textContent = "Connecting…";
          else if (pendingDisconnect) stateLabel.textContent = "Disconnecting…";
          else if (isSelected && !connected) stateLabel.textContent = "Offline — captions fallback";
          else if (isSelected && connected) stateLabel.textContent = "✓ In use";
          else if (connected) stateLabel.textContent = "Use";
          else stateLabel.textContent = "Connect";
          btn.appendChild(label);
          btn.appendChild(stateLabel);
          fragment.appendChild(btn);
        }
        host.replaceChildren(fragment);
      }
    }

    const note = $("out-note");
    if (st.sim) setText(note, "Simulator has no speaker. Captions stay on screen.");
    else if (output.error) setText(note, "Speaker failed: " + output.error + (String(output.error).endsWith(".") ? "" : ".") + " Captions stay on.");
    else if (output.offline_kind === "bluetooth") setText(note, "Bluetooth speaker offline — captions fallback. Pick the speaker to reconnect.");
    else if (output.offline_kind === "usb") setText(note, "USB speaker offline — captions fallback. Reconnect the DAC or pick another device.");
    else if (bt.error) setText(note, "Bluetooth error: " + bt.error);
    else if (scanning) setText(note, "Scanning for nearby Bluetooth speakers… Tap Stop scan to finish early.");
    else if (busy && bt.action === "connect") setText(note, bt.last_message || "Connecting…");
    else if (busy && bt.action === "disconnect") setText(note, bt.last_message || "Disconnecting…");
    else if (!devices.length) setText(note, "No USB or Bluetooth speakers yet. Connect a DAC, pair a Bluetooth speaker, or refresh.");
    else setText(note, "Captions are always on. Pick where replies should play.");

    const testBtn = $("out-test");
    if (testBtn) {
      testBtn.disabled = !!test.active || callActive;
      let testNote;
      if (test.active) testNote = test.message || "Playing test chime…";
      else if (test.message && test.status !== "idle") testNote = test.message;
      else if (output.volume_class) testNote = "Play a 1-second chime at " + output.volume + "%";
      else testNote = "Captions only — connect a speaker";
      setText("out-test-note", testNote);
      let testState = "Test";
      if (test.active) testState = "Playing…";
      else if (test.status === "ok") testState = "Ready";
      else if (test.status === "error") testState = "Failed";
      else if (test.status === "captions") testState = "No speaker";
      setText("out-test-state", testState);
      testBtn.classList.toggle("is-current", test.status === "ok");
      testBtn.classList.toggle("is-offline", test.status === "error" || test.status === "captions");
    }

    const scanBtn = $("out-scan");
    if (scanBtn) {
      scanBtn.disabled = !!st.sim || (busy && !scanning) || callActive;
      setText("out-scan-text", scanning ? "Stop scan" : (busy ? "Bluetooth busy…" : "Scan for Bluetooth speakers…"));
    }
    const refreshBtn = $("out-refresh");
    if (refreshBtn) refreshBtn.disabled = scanning || busy;
  }

  function activeScope() {
    if (!state) return null;
    const ui = state.ui || {};
    if (ui.overlay) {
      const root = $("overlay-" + ui.overlay);
      return root ? { key: "overlay:" + ui.overlay, root: root } : null;
    }
    if (state.tab === "settings") {
      const root = document.querySelector('[data-screen="settings"]');
      return root ? { key: "settings", root: root } : null;
    }
    return null;
  }

  function focusables() {
    const scope = activeScope();
    if (!scope) return [];
    return Array.from(scope.root.querySelectorAll("[data-focus-id]")).filter((el) => {
      if (el.hidden) return false;
      if (typeof el.getClientRects === "function" && el.getClientRects().length === 0) return false;
      return true;
    });
  }

  function clearFocusRings() {
    document.querySelectorAll(".focus-ring").forEach((el) => el.classList.remove("focus-ring"));
  }

  function reportFocus(id) {
    post("/api/action", { action: "set_focus", id: id || null });
  }

  function focusElement(el, options) {
    if (!el) return;
    const opts = options || {};
    clearFocusRings();
    el.classList.add("focus-ring");
    currentFocus = el.dataset.focusId || null;
    if (opts.scroll !== false && typeof el.scrollIntoView === "function") {
      try { el.scrollIntoView({ block: "nearest" }); } catch (err) { /* older engines */ }
    }
    if (opts.report !== false) reportFocus(currentFocus);
  }

  function ensureFocus() {
    const scope = activeScope();
    if (!scope) {
      focusScopeKey = "";
      currentFocus = null;
      clearFocusRings();
      return;
    }
    const list = focusables();
    if (!list.length) {
      focusScopeKey = scope.key;
      currentFocus = null;
      clearFocusRings();
      return;
    }
    const uiFocus = state && state.ui ? state.ui.focus : null;
    if (focusScopeKey !== scope.key) {
      focusScopeKey = scope.key;
      const el = list.find((node) => node.dataset.focusId === uiFocus) || list[0];
      focusElement(el, { scroll: false });
      return;
    }
    const existing = list.find((node) => node.dataset.focusId === currentFocus);
    if (existing) {
      if (!existing.classList.contains("focus-ring")) focusElement(existing, { scroll: false, report: false });
      return;
    }
    const preferred = list.find((node) => node.dataset.focusId === uiFocus) || list[0];
    focusElement(preferred, { scroll: false });
  }

  function moveFocus(delta) {
    const list = focusables();
    if (!list.length) return;
    const steps = Math.max(-4, Math.min(4, Number(delta) || 0));
    if (!steps) return;
    let index = list.findIndex((node) => node.dataset.focusId === currentFocus);
    if (index < 0) index = steps > 0 ? 0 : list.length - 1;
    else index = (index + (steps > 0 ? Math.abs(steps) : -Math.abs(steps)) + list.length * 10) % list.length;
    focusElement(list[index]);
  }

  function activateFocused(id) {
    const scope = activeScope();
    if (!scope) return;
    const list = focusables();
    const targetId = id || currentFocus;
    let el = targetId ? list.find((node) => node.dataset.focusId === targetId) : null;
    if (!el && !id) el = list[0] || null;
    if (!el) {
      toast("Nothing is focused. Turn the wheel to pick a control.", "info");
      return;
    }
    if (el.disabled) {
      toast("That control is not available now.", "warn");
      return;
    }
    focusElement(el, { scroll: false, report: false });
    el.click();
  }

  // ------------------------------------------------------------------
  // Input: physical controls arrive as SSE "input" events.  Wheel scrolls
  // normal screens and moves focus in Settings and dialogs.  In simulation,
  // the keyboard injects the same down/up events so hold and long press work.
  // ------------------------------------------------------------------
  function handleInputEvent(msg) {
    if (!msg || !state) return;
    if (msg.action === "activate") {
      activateFocused(msg.id || null);
      return;
    }
    if (msg.action === "jump-latest") {
      const transcript = $("transcript");
      if (transcript && state.tab === "chat") {
        transcript.scrollTop = transcript.scrollHeight;
        chatFollow = true;
        toast("Showing the latest reply.");
      }
      return;
    }
    if (msg.action !== "wheel") return;
    const delta = Number(msg.delta) || 0;
    if (!delta) return;
    const overlay = state.ui && state.ui.overlay;
    if (overlay === "ambient") return;
    if (overlay || state.tab === "settings") {
      moveFocus(delta);
      return;
    }
    const pane = document.querySelector('[data-scroll="' + state.tab + '"]');
    if (!pane) return;
    const step = delta * 64;
    if (typeof pane.scrollBy === "function") {
      pane.scrollBy({ top: step, behavior: "smooth" });
    } else {
      pane.scrollTop += step;
    }
    if (pane.id === "transcript") {
      const expected = pane.scrollTop + step;
      chatFollow = (pane.scrollHeight - expected - pane.clientHeight) < 48;
    }
  }

  // ------------------------------------------------------------------
  // SSE connection
  // ------------------------------------------------------------------
  function setConnected(ok) {
    if (ok) {
      $("reconnect").hidden = true;
      if (connectionTimer) {
        clearTimeout(connectionTimer);
        connectionTimer = null;
      }
    } else if (state && !connectionTimer) {
      connectionTimer = setTimeout(() => {
        connectionTimer = null;
        if (!source || source.readyState !== 1) $("reconnect").hidden = false;
      }, 1200);
    }
  }

  function hideBoot() {
    if (bootDone) return;
    bootDone = true;
    app.setAttribute("aria-busy", "false");
    const boot = $("boot");
    boot.classList.add("done");
    setTimeout(() => { boot.hidden = true; }, 320);
  }

  function handleMessage(msg) {
    if (!msg || !msg.type) return;
    if (msg.type === "state") {
      state = msg.state;
      hideBoot();
      setConnected(true);
      render();
    } else if (msg.type === "meter") {
      applyMeter(msg);
    } else if (msg.type === "input") {
      handleInputEvent(msg);
    } else if (msg.type === "toast") {
      toast(msg.message, msg.level || "info");
    }
  }

  function connect() {
    if (source) {
      try { source.close(); } catch (err) { /* ignore */ }
    }
    if (typeof EventSource === "undefined") {
      setConnected(false);
      return;
    }
    source = new EventSource("/api/events");
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    source.onmessage = (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch (err) { return; }
      handleMessage(msg);
    };
  }

  // ------------------------------------------------------------------
  // Wiring
  // ------------------------------------------------------------------
  function fitStage() {
    const scale = Math.min(window.innerWidth / 800, window.innerHeight / 480);
    app.style.setProperty("--ui-scale", String(Math.max(0.2, Math.min(scale, 3))));
  }
  window.addEventListener("resize", fitStage);
  fitStage();

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    const scope = activeScope();
    if (scope && scope.root.contains(button) && button.dataset.focusId && button.dataset.action !== "close-overlay") {
      focusElement(button, { scroll: false });
    }
    runAction(button.dataset.action, button);
  });

  function simKeyPayload(event) {
    const key = event.key;
    if (key === "ArrowDown" || key === "ArrowRight") return { type: "wheel", delta: 1 };
    if (key === "ArrowUp" || key === "ArrowLeft") return { type: "wheel", delta: -1 };
    if (key === " " || key === "Enter") return { type: "key", name: "select" };
    if (key === "m" || key === "M") return { type: "key", name: "mute" };
    if (key === "Backspace" || key === "Escape") return { type: "key", name: "back" };
    if (key === "1" || key === "2" || key === "3" || key === "4") {
      return { type: "key", name: "preset", value: Number(key) };
    }
    return null;
  }

  function simKeyId(event) {
    return event.code || event.key;
  }

  function releaseSimKey(event) {
    const id = simKeyId(event);
    const base = simKeys.get(id);
    if (!base) return false;
    simKeys.delete(id);
    post("/api/input", Object.assign({}, base, { phase: "up" }));
    return true;
  }

  document.addEventListener("keydown", (event) => {
    if (!state || !state.sim) return;
    const tag = event.target && event.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || event.metaKey || event.ctrlKey || event.altKey) return;
    const payload = simKeyPayload(event);
    if (!payload) return;
    event.preventDefault();
    if (payload.type === "wheel") {
      post("/api/input", payload);
      return;
    }
    const id = simKeyId(event);
    if (event.repeat || simKeys.has(id)) return;
    simKeys.set(id, payload);
    post("/api/input", Object.assign({}, payload, { phase: "down" }));
  });

  document.addEventListener("keyup", (event) => {
    if (!state || !state.sim) return;
    const payload = simKeyPayload(event);
    if (!payload || payload.type === "wheel") return;
    if (!simKeys.has(simKeyId(event))) return;
    event.preventDefault();
    releaseSimKey(event);
  });

  window.addEventListener("blur", () => {
    for (const [id, base] of Array.from(simKeys.entries())) {
      simKeys.delete(id);
      post("/api/input", Object.assign({}, base, { phase: "up" }));
    }
  });

  const transcriptPane = $("transcript");
  if (transcriptPane) {
    transcriptPane.addEventListener("scroll", () => {
      chatFollow = transcriptPane.scrollHeight - transcriptPane.scrollTop - transcriptPane.clientHeight < 48;
    }, { passive: true });
  }

  updateClock();
  setInterval(updateClock, 1000);
  connect();
})();
