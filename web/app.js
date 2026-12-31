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

  function shortLabel(label) {
    const text = String(label || "").replace(/\s*\((?:plughw:[^)]*|Bluetooth)\)\s*$/, "");
    return text.length > 20 ? text.slice(0, 19) + "…" : text;
  }

  function outputShort(output) {
    if (!output) return "Captions";
    if (output.kind === "sim") return "Simulator";
    if (output.kind === "none") return "Captions";
    if (output.kind === "bluetooth" && output.connected === false) return "Captions";
    return shortLabel(output.label || output.resolved || "Speaker");
  }

  function selectedOutputLabel(output, selected) {
    if (selected === "auto") {
      if (output && output.kind === "none") return "Auto · captions";
      if (output && output.kind === "bluetooth") return "Auto · Bluetooth";
      return "Auto";
    }
    if (selected === "none") return "Captions only";
    if (output && output.kind === "bluetooth" && output.connected === false) return "Bluetooth offline";
    return shortLabel(output && output.label ? output.label : selected);
  }

  function outputSub(output, selected) {
    if (!output) return "";
    if (output.error) return "Failed: " + output.error;
    if (output.kind === "bluetooth" && output.connected === false) return "Offline — captions fallback";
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
    else if (output.kind === "bluetooth" && output.connected === false) setChip("chip-out", "BT offline", "warn");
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
    } else if (output.kind === "bluetooth" && output.connected === false) {
      setPill("dash-out-pill", "Offline", "warn");
      setText("dash-out-main", "Bluetooth speaker offline.");
      setText("dash-out-sub", "Captions stay on. Reconnect the speaker in Settings.");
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

    renderBluetooth(st);

    // Conversation card
    setPill("set-timeout-pill", fmtTimeout(settings.idle_timeout_s), null);
    setText("set-idle-btn", fmtTimeout(settings.idle_timeout_s));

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

    if (simulated) setPill("set-bt-pill", "Simulator", "accent");
    else if (scanning) setPill("set-bt-pill", "Scanning…", "accent");
    else if (busy) setPill("set-bt-pill", bt.action === "connect" ? "Connecting…" : "Pairing…", "accent");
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
    scanBtn.disabled = simulated || scanning || busy;
    setText("bt-scan-text", scanning ? "Scanning…" : (busy ? "Bluetooth busy…" : (devices.length ? "Scan again" : "Scan for speakers")));

    const empty = $("set-bt-empty");
    if (simulated) {
      empty.hidden = false;
      setText(empty, "No Bluetooth speaker in the simulator. On device, scan here to pair a speaker.");
    } else if (!devices.length) {
      empty.hidden = false;
      setText(empty, scanning
        ? "Scanning for nearby speakers…"
        : "No Bluetooth audio devices yet. Put your speaker in pairing mode, then tap Scan.");
    } else {
      empty.hidden = true;
    }

    const list = $("bt-list");
    const sig = JSON.stringify({
      simulated, scanning, busy, selectedOutput,
      action: bt.action, pending: bt.pending_mac,
      devices: devices.map((d) => [d.mac, d.name, d.paired, d.connected, d.id]),
    });
    if (sig === lastBluetoothSig) return;
    lastBluetoothSig = sig;
    list.hidden = !devices.length;
    const fragment = document.createDocumentFragment();
    for (const dev of devices) {
      const pending = busy && bt.pending_mac === dev.mac;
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
      if (pending) state.textContent = "Connecting…";
      else if (dev.connected) state.textContent = dev.id === selectedOutput ? "Connected · in use" : "Connected";
      else if (dev.paired) state.textContent = "Paired · not connected";
      else state.textContent = "Found · ready to pair";
      info.appendChild(name);
      info.appendChild(state);

      const button = document.createElement("button");
      button.type = "button";
      button.className = "bt-use-btn" + (dev.connected && dev.id === selectedOutput ? " is-current" : "");
      button.dataset.action = "connect-bluetooth";
      button.dataset.mac = dev.mac || "";
      if (pending) button.textContent = "Connecting…";
      else if (dev.connected && dev.id === selectedOutput) button.textContent = "In use";
      else if (dev.connected) button.textContent = "Use";
      else if (dev.paired) button.textContent = "Connect";
      else button.textContent = "Pair & use";
      button.disabled = simulated || busy || scanning || (dev.connected && dev.id === selectedOutput);
      button.setAttribute("aria-label", button.textContent + " " + (dev.name || "Bluetooth speaker"));

      row.appendChild(info);
      row.appendChild(button);
      fragment.appendChild(row);
    }
    list.replaceChildren(fragment);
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
    try {
      setText("face-date", now.toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" }));
    } catch (err) {
      setText("face-date", now.getFullYear() + "-" + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0"));
    }
    updateTimer();
  }

  // ------------------------------------------------------------------
  // Network calls
  // ------------------------------------------------------------------
  async function post(path, body) {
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

  async function runAction(action, button) {
    if (action === "set-tab") {
      await post("/api/action", { action: "set_tab", tab: button.dataset.tab });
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
      await post("/api/action", { action: "scan_bluetooth" });
    } else if (action === "connect-bluetooth") {
      const mac = button.dataset.mac;
      if (!state || state.sim || !mac) return;
      await post("/api/action", { action: "connect_bluetooth", mac: mac });
    }
  }

  // ------------------------------------------------------------------
  // Input: physical controls arrive as SSE "input" events; wheel scrolls
  // the active screen.  In simulation, the keyboard injects the same events.
  // ------------------------------------------------------------------
  function handleInputEvent(msg) {
    if (!msg || msg.action !== "wheel" || !state) return;
    const pane = document.querySelector('[data-scroll="' + state.tab + '"]');
    if (!pane) return;
    const delta = Number(msg.delta) || 0;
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
    runAction(button.dataset.action, button);
  });

  document.addEventListener("keydown", (event) => {
    if (!state || !state.sim) return;
    const tag = event.target && event.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || event.metaKey || event.ctrlKey || event.altKey) return;
    let payload = null;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") payload = { type: "wheel", delta: 1 };
    else if (event.key === "ArrowUp" || event.key === "ArrowLeft") payload = { type: "wheel", delta: -1 };
    else if (event.key === " " || event.key === "Enter") payload = { type: "key", name: "select" };
    else if (event.key === "m" || event.key === "M") payload = { type: "key", name: "mute" };
    else if (event.key === "Backspace" || event.key === "Escape") payload = { type: "key", name: "back" };
    else if (event.key === "1" || event.key === "2" || event.key === "3" || event.key === "4") {
      payload = { type: "key", name: "preset", value: Number(event.key) };
    }
    if (!payload) return;
    event.preventDefault();
    post("/api/input", payload);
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
