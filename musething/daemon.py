"""Muse Thing daemon: call state machine, inputs, dashboard data and events."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

from . import __version__
from .audio import (
    FRAME_BYTES,
    FRAME_SECONDS,
    AlsaMic,
    MicError,
    SimMic,
    generate_test_tone,
    list_playback_devices,
    make_output,
    output_volume_class,
    resolve_output,
)
from .bluetooth_audio import (
    BluetoothAudioController,
    bluetooth_output_id,
    is_bluetooth_output,
    mac_from_output_id,
    normalize_mac,
)
from .input import EvdevInput
from .settings import (
    CHOICES,
    ONBOARDING_STEPS,
    TABS,
    SettingsError,
    SettingsStore,
    validate_setting,
)
from .system_info import NetworkMonitor, read_system
from . import wakeword as wakeword_support
from .voice import (
    AudioChunk,
    CallHooks,
    InputSuppressed,
    PairingController,
    PlaybackFlushed,
    RealMuseBackend,
    ResponseDone,
    ResponseStarted,
    SimMuseBackend,
    TranscriptDelta,
    TranscriptDone,
    VoiceError,
    Working,
    read_muse_status,
)

log = logging.getLogger("musething.daemon")

MAX_TRANSCRIPT = 80
LONG_PRESS_S = 0.75
AUTO_RECONNECT_DELAYS = (0.0, 1.0, 2.0, 4.0)
WAKE_RETRY_SECONDS = 5.0

OVERLAY_DEFAULTS = {
    "quick-settings": "qs-mute",
    "quick-actions": "qa-call",
    "output": "out-auto",
    "legend": "legend-tab-buttons",
    "setup": "setup-primary",
    "diagnostics": "diag-close",
    "ambient": None,
}
CALL_FOCUS_IDS = {"set-mute-btn", "set-out-btn"}

_PHASE_LABELS = {
    "idle": "idle",
    "starting": "starting",
    "listening": "listening",
    "thinking": "thinking",
    "speaking": "speaking",
}


def describe_end_reason(reason: str | None) -> str:
    """Turn a VoiceCall termination reason into a short line for the UI."""
    if not reason:
        return "Call ended."
    return {
        "user": "Call ended.",
        "idle_timeout": "Call ended after a quiet pause.",
        "overall_timeout": "Call reached its time limit.",
        "remote_end": "Muse ended the call.",
        "no_speech": "Call ended: no speech detected.",
        "wake_backlog": "Audio capture fell behind before the call started.",
        "error": "Call failed.",
    }.get(reason, f"Call ended ({reason.replace('_', ' ')}).")


class Hub:
    """Fan out JSON messages to Server-Sent Events clients."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=128)
        self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._queues.discard(queue)

    def publish(self, message: dict) -> None:
        try:
            payload = json.dumps(message, separators=(",", ":"), ensure_ascii=False)
        except (TypeError, ValueError):
            log.exception("could not encode event %r", message.get("type"))
            return
        for queue in list(self._queues):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def client_count(self) -> int:
        return len(self._queues)


class MuseThingDaemon:
    """Owns all runtime state for one Muse Thing device or simulator."""

    def __init__(
        self,
        *,
        sim: bool = False,
        state_dir: Path,
        enable_probes: bool = True,
        backend=None,
        mic=None,
        bluetooth=None,
        output_factory=None,
        wake_detector_factory=None,
        wake_listener_factory=None,
        long_press_s: float = LONG_PRESS_S,
    ) -> None:
        self.sim = bool(sim)
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.started_mono = time.monotonic()
        self.loop = asyncio.get_running_loop()

        self.store = SettingsStore(self.state_dir / "settings.json")
        self.settings = self.store.settings

        self._devices: list[dict] = []
        self._output_factory = output_factory or make_output
        self.bluetooth = bluetooth if bluetooth is not None else BluetoothAudioController(
            self.loop,
            self._bluetooth_changed,
            sim=self.sim,
            on_connected=self._bluetooth_connected,
            on_disconnected=self._bluetooth_disconnected,
            on_forgotten=self._bluetooth_forgotten,
        )
        if self.sim:
            self.mic = mic if mic is not None else SimMic()
            self.backend = backend if backend is not None else SimMuseBackend()
        else:
            self.mic = mic if mic is not None else AlsaMic(
                device=self.settings.mic_device,
                channels=self.settings.mic_channels,
                rate=self.settings.mic_rate,
                gain_db=self.settings.mic_gain_db,
            )
            self.backend = backend if backend is not None else RealMuseBackend(
                output_devices=self._output_devices
            )
            self._devices = list_playback_devices()
        self.mic.muted = bool(self.settings.mic_muted)
        self.mic.bind_loop(self.loop)

        self.hub = Hub()
        self.tab = "home"
        self.overlay: str | None = None
        self.focus: str | None = None
        self.long_press_s = max(0.01, float(long_press_s))
        self._keys_down: dict[str, dict] = {}
        self._key_timers: dict[str, asyncio.Task] = {}
        self._last_gesture: dict | None = None
        self.transcript: list[dict] = []
        self._next_entry_id = 1
        self._bubbles: dict[str, dict] = {}

        self._call_task: asyncio.Task | None = None
        self._call_gen = 0
        self._active = False
        self._ready = False
        self._working = False
        self._speaking_until = 0.0
        self._started_at: float | None = None
        self._ready_at: float | None = None
        self._ended_at: float | None = None
        self._reason: str | None = None
        self._error: str | None = None
        self._error_code: str | None = None
        self._stop_reason: str | None = None
        self._last_phase = "idle"
        self._last_meter_key = None
        self._output_error: str | None = None
        self.speaker_test_seconds = 1.0
        self._speaker_test = {
            "active": False,
            "status": "idle",
            "message": "",
            "route": None,
            "volume": None,
            "at": None,
        }
        self._speaker_test_task: asyncio.Task | None = None
        self._speaker_test_gen = 0
        self._auto_reconnect_mac: str | None = None
        self._auto_reconnect_gen = 0
        self._stopping = False
        self._wake_detector_factory = wake_detector_factory
        self._wake_listener_factory = wake_listener_factory
        self._wake_detector = None
        self._wake_detector_sensitivity: str | None = None
        self._wake_task: asyncio.Task | None = None
        self._wake_listener = None
        self._wake_input = None
        self._wake_state = "off"
        self._wake_problem: str | None = None
        self._wake_gen = 0

        self._muse = read_muse_status(self.sim)
        self.pairing = PairingController(self.loop, self._pairing_changed, sim=self.sim)
        self.net = NetworkMonitor() if enable_probes else None
        self._network_initial = {
            "online": None,
            "iface": None,
            "ip": None,
            "usb": False,
            "usb_ip": None,
            "checked_at": None,
        }
        self._system = read_system()

        self._input: EvdevInput | None = None
        self._ticker_task: asyncio.Task | None = None
        self._bg: set[asyncio.Task] = set()
        self._started = False
        self._last_pair_publish = 0.0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._stopping = False
        if self.net is not None:
            self.net.start()
        if not self.sim:
            refresh = getattr(self.bluetooth, "refresh", None)
            if callable(refresh):
                refresh()
            self._input = EvdevInput(self._on_input_event, self.loop)
            self._input.start()
            if self._auto_reconnect_target() is not None:
                self._spawn(self._auto_reconnect())
        self._ticker_task = asyncio.create_task(self._ticker(), name="musething-ticker")
        if not self.settings.onboarding_complete and self.overlay is None:
            self.open_overlay("setup")
        if self.settings.wake_word_enabled:
            self._schedule_wake()

    async def stop(self) -> None:
        self._stopping = True
        for task in list(self._key_timers.values()):
            task.cancel()
        if self._key_timers:
            await asyncio.gather(*list(self._key_timers.values()), return_exceptions=True)
        self._key_timers.clear()
        self._keys_down.clear()
        if self._ticker_task is not None:
            self._ticker_task.cancel()
            try:
                await self._ticker_task
            except asyncio.CancelledError:
                pass
            self._ticker_task = None
        await self._stop_speaker_test("Speaker test stopped.")
        await self._stop_wake_listener()
        if self._active:
            await self.end_call("user")
        self._close_wake_detector()
        for task in list(self._bg):
            task.cancel()
        if self._bg:
            await asyncio.gather(*list(self._bg), return_exceptions=True)
        if self.net is not None:
            await self.net.stop()
        if self._input is not None:
            self._input.stop()
            self._input = None
        if self.mic.active:
            await asyncio.to_thread(self.mic.stop)

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._bg.add(task)

        def done(finished: asyncio.Task) -> None:
            self._bg.discard(finished)
            if not finished.cancelled():
                exc = finished.exception()
                if exc is not None:
                    log.error("background task failed: %s", exc)

        task.add_done_callback(done)
        return task

    def _on_input_event(self, action: dict) -> None:
        self._spawn(self.handle_input(action))

    # ------------------------------------------------------------------
    # Events / publishing
    # ------------------------------------------------------------------
    def toast(self, message: str, level: str = "info") -> None:
        self.hub.publish({
            "type": "toast",
            "message": str(message)[:240],
            "level": level if level in ("info", "warn", "error") else "info",
        })

    def _output_devices(self) -> list[dict]:
        """Playback choices: ALSA cards first, then paired/connected Bluetooth."""
        devices = [dict(device) for device in self._devices]
        if not self.sim:
            seen = {device.get("id") for device in devices}
            for device in self.bluetooth.snapshot().get("devices", []):
                ident = device.get("id")
                if ident in seen or not (device.get("paired") or device.get("connected")):
                    continue
                seen.add(ident)
                mac = device.get("mac")
                alias = self.settings.bluetooth_aliases.get(normalize_mac(mac) or "")
                name = alias or device.get("name") or ident
                devices.append({
                    "id": ident,
                    "label": f"{name} (Bluetooth)" if alias else (device.get("label") or f"{name} (Bluetooth)"),
                    "kind": "bluetooth",
                    "mac": mac,
                    "paired": bool(device.get("paired")),
                    "connected": bool(device.get("connected")),
                })
        return devices

    def _bluetooth_changed(self) -> None:
        self.publish_state()

    def _bluetooth_name(self, mac: object, fallback: object = None) -> str:
        clean = normalize_mac(mac)
        if clean is not None and clean in self.settings.bluetooth_aliases:
            return self.settings.bluetooth_aliases[clean]
        return str(fallback or clean or "Bluetooth speaker")

    def _auto_reconnect_target(self) -> str | None:
        """Return the saved speaker if the current output wants it."""
        mac = normalize_mac(self.settings.last_bluetooth_mac)
        if mac is None:
            return None
        if self.settings.output_device not in ("auto", bluetooth_output_id(mac)):
            return None
        return mac

    def _bluetooth_is_connected(self, mac: str) -> bool:
        return any(
            device.get("mac") == mac and device.get("connected")
            for device in self.bluetooth.snapshot().get("devices", [])
        )

    def _cancel_auto_reconnect(self) -> None:
        """Stop retries; keep a live auto attempt marked until it finishes."""
        self._auto_reconnect_gen += 1
        if not self.bluetooth.is_busy():
            self._auto_reconnect_mac = None

    async def _auto_reconnect(self) -> None:
        """Reconnect the last speaker after boot refresh, retrying briefly."""
        mac = self._auto_reconnect_target()
        if mac is None:
            return
        gen = self._auto_reconnect_gen
        last_error: str | None = None
        try:
            for delay in AUTO_RECONNECT_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                while getattr(self.bluetooth, "refreshing", False):
                    await asyncio.sleep(0.05)
                if gen != self._auto_reconnect_gen or self._auto_reconnect_target() != mac:
                    return
                if self._bluetooth_is_connected(mac):
                    return
                # Mark only the live attempt, not the wait between retries.
                self._auto_reconnect_mac = mac
                last_error = None
                ok, message = self.bluetooth.connect(mac)
                if not ok:
                    self._auto_reconnect_mac = None
                    last_error = message
                    if gen != self._auto_reconnect_gen:
                        return
                    continue
                while self.bluetooth.is_busy():
                    await asyncio.sleep(0.05)
                if self._auto_reconnect_mac != mac:
                    return
                # The worker finished without a success callback.
                self._auto_reconnect_mac = None
                if gen != self._auto_reconnect_gen or self._auto_reconnect_target() != mac:
                    return
            detail = f": {last_error}" if last_error else ""
            log.info("could not auto-reconnect Bluetooth speaker %s%s", mac, detail)
        finally:
            if self._auto_reconnect_mac == mac:
                self._auto_reconnect_mac = None

    def _bluetooth_connected(self, mac: str, name: str) -> None:
        self._cancel_speaker_test()
        auto = self._auto_reconnect_mac == mac
        if auto:
            self._auto_reconnect_mac = None
        display = self._bluetooth_name(mac, name)
        save_needed = False
        if self.settings.last_bluetooth_mac != mac:
            self.settings.last_bluetooth_mac = mac
            save_needed = True
        if not auto:
            self.settings.output_device = bluetooth_output_id(mac)
            save_needed = True
        if save_needed and not self._save_settings():
            log.warning("could not save Bluetooth output settings")
            self.toast("Speaker connected, but the output setting could not be saved.", "warn")
            return
        if auto:
            self.toast(f"Reconnected to {display}. Captions stay on.")
        else:
            self.toast(f"Connected to {display}. Replies play on the speaker and stay as captions.")
        self.publish_state()

    def _bluetooth_disconnected(self, mac: str, name: str) -> None:
        self._cancel_speaker_test()
        self.toast(f"Disconnected from {self._bluetooth_name(mac, name)}. Captions stay on.")
        self.publish_state()

    def _bluetooth_forgotten(self, mac: str, name: str) -> None:
        self._cancel_speaker_test()
        display = self._bluetooth_name(mac, name)
        clean = normalize_mac(mac)
        if clean is None:
            return
        changed = False
        if self.settings.bluetooth_aliases.pop(clean, None) is not None:
            changed = True
        if self.settings.last_bluetooth_mac == clean:
            self.settings.last_bluetooth_mac = ""
            changed = True
        if self.settings.output_device == bluetooth_output_id(clean):
            self.settings.output_device = "auto"
            changed = True
        self._output_error = None
        if changed and not self._save_settings():
            log.warning("could not save settings after forgetting Bluetooth speaker")
            self.toast(f"Forgot {display}, but settings could not be saved.", "warn")
            self.publish_state()
            return
        self.toast(f"Forgot {display}. Captions stay on.")
        self.publish_state()

    def _volume_setting_for(self, choice: dict) -> tuple[str | None, str | None, int | None]:
        """Return the saved-volume key, route class, and active volume."""
        volume_class = output_volume_class(choice)
        if volume_class == "bluetooth":
            return "volume_bluetooth", volume_class, int(self.settings.volume_bluetooth)
        if volume_class == "device":
            return "volume_device", volume_class, int(self.settings.volume_device)
        return None, None, None

    def publish_state(self) -> None:
        self.hub.publish({"type": "state", "state": self.snapshot()})

    def _publish_meter(self, force: bool = False) -> None:
        meter = self.mic.meter()
        key = (
            round(float(meter["level"]), 2),
            round(float(meter["dbfs"]), 0),
            bool(meter["active"]),
            bool(meter["muted"]),
            meter["error"],
        )
        if not force and key == self._last_meter_key:
            return
        self._last_meter_key = key
        self.hub.publish({"type": "meter", **meter})

    # ------------------------------------------------------------------
    # Transcript
    # ------------------------------------------------------------------
    def _add_entry(self, role: str, text: str, *, final: bool = True,
                   response_id: str | None = None) -> dict:
        entry = {
            "id": self._next_entry_id,
            "role": role,
            "text": text,
            "final": bool(final),
            "interrupted": False,
            "ts": time.time(),
            "rid": response_id,
        }
        self._next_entry_id += 1
        self.transcript.append(entry)
        while len(self.transcript) > MAX_TRANSCRIPT:
            removed = self.transcript.pop(0)
            for key, value in list(self._bubbles.items()):
                if value is removed:
                    del self._bubbles[key]
        return entry

    def _remove_entry(self, entry: dict) -> None:
        for index, existing in enumerate(self.transcript):
            if existing is entry:
                del self.transcript[index]
                break

    def _finalize_partial_bubbles(self, interrupted: bool) -> None:
        for entry in list(self.transcript):
            if entry["role"] == "muse" and not entry["final"]:
                if not entry["text"]:
                    self._remove_entry(entry)
                else:
                    entry["final"] = True
                    if interrupted:
                        entry["interrupted"] = True

    def _last_reply(self) -> dict | None:
        for entry in reversed(self.transcript):
            if entry["role"] == "muse" and entry["text"]:
                return {
                    "text": entry["text"],
                    "ts": entry["ts"],
                    "final": entry["final"],
                    "interrupted": entry["interrupted"],
                }
        return None

    def _caption(self, phase: str) -> dict:
        """Text caption for the Avatar: current Muse words or a short state line."""
        reply = self._last_reply()
        if not self._active:
            if self._error:
                return {
                    "source": "error",
                    "text": self._error,
                    "live": False,
                    "hint": False,
                    "final": True,
                    "interrupted": False,
                }
            if reply is not None:
                return {
                    "source": "muse",
                    "text": reply["text"],
                    "live": False,
                    "hint": False,
                    "final": bool(reply["final"]),
                    "interrupted": bool(reply["interrupted"]),
                }
            return {
                "source": "state",
                "text": (
                    "Say “Hey Muse” or press the dial."
                    if self._wake_public_state() == "listening"
                    else "Microphone is muted. Press M to unmute."
                    if self._wake_public_state() == "muted"
                    else "Press the dial and just talk."
                ),
                "live": False,
                "hint": True,
                "final": True,
                "interrupted": False,
            }
        if (
            reply is not None
            and self._started_at is not None
            and reply["ts"] >= self._started_at
        ):
            interrupted = bool(reply["interrupted"])
            return {
                "source": "muse",
                "text": reply["text"],
                "live": bool(
                    not interrupted and (not reply["final"] or phase == "speaking")
                ),
                "hint": False,
                "final": bool(reply["final"]),
                "interrupted": interrupted,
            }
        if phase == "starting":
            text = "Connecting to Muse…"
        elif phase == "listening":
            text = (
                "Microphone is muted. Press M to unmute."
                if self.mic.muted
                else "Listening…"
            )
        elif phase == "thinking":
            text = "Thinking…"
        else:
            text = "Muse is answering…"
        live = phase in ("thinking", "speaking") or (
            phase == "listening" and not self.mic.muted
        )
        return {
            "source": "state",
            "text": text,
            "live": live,
            "hint": True,
            "final": False,
            "interrupted": False,
        }

    # ------------------------------------------------------------------
    # Call state machine
    # ------------------------------------------------------------------
    def _phase(self) -> str:
        if not self._active:
            return "idle"
        if not self._ready:
            return "starting"
        if time.monotonic() < self._speaking_until:
            return "speaking"
        if self._working:
            return "thinking"
        return "listening"

    def _update_phase(self) -> None:
        phase = self._phase()
        if phase != self._last_phase:
            self._last_phase = phase
            self.publish_state()

    def _fail_preflight(self, message: str, code: str) -> None:
        self._error = message
        self._error_code = code
        self._reason = "error"
        self._ended_at = time.time()
        self._active = False
        self._ready = False
        self._working = False
        self._speaking_until = 0.0
        self._last_phase = "idle"
        self._add_entry("system", f"Call failed: {message}")
        self._bubbles.clear()
        self.toast(message, "error")
        self.publish_state()

    def _close_wake_detector(self) -> None:
        detector = self._wake_detector
        self._wake_detector = None
        self._wake_detector_sensitivity = None
        wakeword_support.close_detector(detector)

    def _wake_public_state(self) -> str:
        if not self.settings.wake_word_enabled:
            return "off"
        if self._active:
            return "paused"
        if self.mic.muted:
            return "muted"
        if self._wake_state == "off":
            return "starting"
        return self._wake_state

    def _set_wake_state(
        self,
        state: str,
        problem: str | None = None,
        *,
        gen: int | None = None,
        publish: bool = True,
    ) -> None:
        if gen is not None and gen != self._wake_gen:
            return
        changed = state != self._wake_state or problem != self._wake_problem
        self._wake_state = state
        self._wake_problem = problem
        if changed and publish:
            self.publish_state()

    def _schedule_wake(self) -> None:
        if self._stopping or self._active or not self.settings.wake_word_enabled:
            return
        task = self._wake_task
        if task is not None and not task.done():
            return
        self._wake_gen += 1
        gen = self._wake_gen
        self._set_wake_state("starting", None, gen=gen, publish=False)
        task = asyncio.create_task(self._wake_loop(gen), name="musething-wake")
        self._wake_task = task

        def done(finished: asyncio.Task) -> None:
            if self._wake_task is finished:
                self._wake_task = None

        task.add_done_callback(done)
        self.publish_state()

    async def _stop_wake_listener(self) -> None:
        self._wake_gen += 1
        task = self._wake_task
        self._wake_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        listener = self._wake_listener
        self._wake_listener = None
        if listener is not None:
            try:
                await listener.aclose()
            except Exception:
                log.warning("could not close wake-word listener", exc_info=True)
        if not self._active and self.mic.active:
            try:
                await asyncio.to_thread(self.mic.stop)
            except Exception:
                log.warning("microphone stop failed after wake listening", exc_info=True)

    async def _wake_reconfigure(self) -> None:
        await self._stop_wake_listener()
        if self._stopping:
            return
        if not self.settings.wake_word_enabled:
            self._wake_state = "off"
            self._wake_problem = None
            if not self._active:
                self._close_wake_detector()
            self.publish_state()
            return
        if self._active:
            self.publish_state()
            return
        self._schedule_wake()

    async def _wake_loop(self, gen: int) -> None:
        while True:
            retry = await self._wake_attempt(gen)
            if not retry or gen != self._wake_gen:
                return
            await asyncio.sleep(WAKE_RETRY_SECONDS)

    async def _wake_attempt(self, gen: int) -> bool:
        """Run one idle listening attempt; return True to retry shortly."""
        listener = None
        handed_off = False
        try:
            if gen != self._wake_gen or self._active or self._stopping:
                return False
            self._set_wake_state("starting", None, gen=gen)
            try:
                await asyncio.to_thread(self.mic.start)
            except MicError as exc:
                self._set_wake_state("error", str(exc)[:180], gen=gen)
                return True
            except Exception as exc:
                self._set_wake_state(
                    "error", f"Microphone could not start ({type(exc).__name__}).", gen=gen
                )
                return True
            if gen != self._wake_gen:
                return False
            sensitivity = self.settings.wake_sensitivity
            try:
                if (
                    self._wake_detector is not None
                    and self._wake_detector_sensitivity != sensitivity
                ):
                    self._close_wake_detector()
                if self._wake_detector is None:
                    factory = self._wake_detector_factory or wakeword_support.create_detector
                    self._wake_detector = factory(sensitivity)
                    self._wake_detector_sensitivity = sensitivity
            except wakeword_support.WakeWordSetupError as exc:
                state = "unavailable" if exc.unavailable else "error"
                self._set_wake_state(state, str(exc)[:180], gen=gen)
                return not exc.unavailable
            except Exception as exc:
                self._set_wake_state(
                    "error",
                    f"Wake word could not start ({type(exc).__name__}).",
                    gen=gen,
                )
                return True
            try:
                factory = self._wake_listener_factory or wakeword_support.create_listener
                listener = factory(self.mic.frames(), self._wake_detector)
            except wakeword_support.WakeWordSetupError as exc:
                state = "unavailable" if exc.unavailable else "error"
                self._set_wake_state(state, str(exc)[:180], gen=gen)
                return not exc.unavailable
            except Exception as exc:
                self._set_wake_state(
                    "error",
                    f"Wake-word listener could not start ({type(exc).__name__}).",
                    gen=gen,
                )
                return True
            self._wake_listener = listener
            self._set_wake_state("listening", None, gen=gen)
            try:
                detected = await listener.wait()
            except wakeword_support.WakeWordSetupError as exc:
                state = "unavailable" if exc.unavailable else "error"
                self._set_wake_state(state, str(exc)[:180], gen=gen)
                return not exc.unavailable
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("wake-word listener failed")
                self._set_wake_state(
                    "error", f"Wake-word listener failed ({type(exc).__name__}).", gen=gen
                )
                return True
            if gen != self._wake_gen:
                return False
            if not detected:
                self._set_wake_state(
                    "error", "Microphone stopped while waiting for Hey Muse.", gen=gen
                )
                return True
            self._wake_listener = None
            accepted = await self._begin_call(wake_input=listener)
            if accepted:
                handed_off = True
                return False
            if self._active:
                return False
            self._set_wake_state(
                "error", self._error or "The call could not start.", gen=gen
            )
            return True
        except asyncio.CancelledError:
            raise
        except wakeword_support.WakeWordSetupError as exc:
            state = "unavailable" if exc.unavailable else "error"
            self._set_wake_state(state, str(exc)[:180], gen=gen)
            return not exc.unavailable
        except Exception as exc:
            log.exception("wake-word listener failed")
            self._set_wake_state(
                "error", f"Wake-word listener failed ({type(exc).__name__}).", gen=gen
            )
            return True
        finally:
            if self._wake_listener is listener:
                self._wake_listener = None
            if listener is not None and not handed_off:
                try:
                    await listener.aclose()
                except Exception:
                    log.warning("could not close wake-word listener", exc_info=True)
            if (
                not handed_off
                and gen == self._wake_gen
                and not self._active
                and not self._stopping
                and self.mic.active
            ):
                try:
                    await asyncio.to_thread(self.mic.stop)
                except Exception:
                    log.warning("microphone stop failed after wake listening", exc_info=True)

    async def toggle_call(self) -> None:
        if self._active:
            await self.end_call("user")
        else:
            await self.start_call()

    async def start_call(self) -> None:
        if self._active:
            return
        await self._stop_wake_listener()
        if self._active:
            return
        if not await self._begin_call():
            if self.settings.wake_word_enabled:
                self._schedule_wake()

    async def _begin_call(self, wake_input=None) -> bool:
        if self._active:
            return False
        if wake_input is not None and self.overlay is not None:
            self.overlay = None
            self.focus = None
        if self._speaker_test_task is not None and not self._speaker_test_task.done():
            await self._stop_speaker_test("Speaker test stopped for the call.")
        if self.pairing.is_open() or self.pairing.is_busy():
            self._fail_preflight("Pairing is open. Finish pairing first.", "pairing_busy")
            return False
        if not self.sim and self.bluetooth.is_connecting():
            self._fail_preflight(
                "Bluetooth speaker setup is busy. Wait for it to finish.",
                "bluetooth_busy",
            )
            return False
        if not self.sim:
            self.refresh_muse_status()
            if not self._muse.get("paired"):
                message = self._muse.get("problem") or (
                    "Not paired yet. Add an SDK token and pair in Settings."
                )
                self._fail_preflight(message, "not_paired")
                return False

        self._call_gen += 1
        gen = self._call_gen
        now = time.time()
        self._active = True
        self._ready = False
        self._working = False
        self._speaking_until = 0.0
        self._output_error = None
        self._error = None
        self._error_code = None
        self._reason = None
        self._started_at = now
        self._ready_at = None
        self._ended_at = None
        self._stop_reason = None
        self._wake_input = wake_input
        self._bubbles.clear()
        self._last_phase = "starting"
        self.publish_state()
        self._call_task = asyncio.create_task(
            self._run_call(gen, wake_input), name="musething-call"
        )
        return True

    async def end_call(self, reason: str = "user") -> None:
        if not self._active:
            return
        self._stop_reason = reason
        task = self._call_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("call task raised during shutdown")

    async def _run_call(self, gen: int, wake_input=None) -> None:
        reason: str | None = None
        error: str | None = None
        code: str | None = None
        try:
            await asyncio.to_thread(self.mic.start)
            hooks = CallHooks(self, gen)
            if wake_input is None:
                reason = await self.backend.run(
                    mic=self.mic, settings=self.settings, hooks=hooks
                )
            else:
                reason = await self.backend.run(
                    mic=self.mic,
                    settings=self.settings,
                    hooks=hooks,
                    wake_input=wake_input,
                )
        except asyncio.CancelledError:
            reason = self._stop_reason or "user"
        except VoiceError as exc:
            error, code, reason = exc.message, exc.code, "error"
        except MicError as exc:
            error, code, reason = str(exc), "mic", "error"
        except Exception as exc:
            log.exception("voice call failed")
            detail = str(exc).strip()
            error = f"Voice call failed ({type(exc).__name__})" + (
                f": {detail[:140]}" if detail else "."
            )
            code, reason = "internal", "error"
        finally:
            if wake_input is not None:
                if self._wake_input is wake_input:
                    self._wake_input = None
                try:
                    await wake_input.aclose()
                except Exception:
                    log.warning("could not close wake-word listener", exc_info=True)
            try:
                await asyncio.to_thread(self.mic.stop)
            except Exception:
                log.warning("microphone stop failed", exc_info=True)
            if gen == self._call_gen:
                self._active = False
                self._ready = False
                self._working = False
                self._speaking_until = 0.0
                self._ended_at = time.time()
                self._finalize_partial_bubbles(interrupted=True)
                if error is not None:
                    self._error = error
                    self._error_code = code
                    self._reason = "error"
                else:
                    self._reason = reason or self._stop_reason or "remote_end"
                self._bubbles.clear()
                self._last_phase = "idle"
                if not self.settings.wake_word_enabled:
                    self._close_wake_detector()
                if self._error:
                    self._add_entry("system", f"Call failed: {self._error}")
                    self.toast(self._error, "error")
                else:
                    self._add_entry("system", describe_end_reason(self._reason))
                self.refresh_muse_status()
                self._publish_meter(force=True)
                self.publish_state()
                if not self._stopping:
                    self._schedule_wake()

    def call_ready(self, gen: int) -> None:
        if gen != self._call_gen or not self._active or self._ready:
            return
        self._ready = True
        self._ready_at = time.time()
        self._add_entry("system", "Conversation started")
        self._last_phase = self._phase()
        self.publish_state()

    def output_failed(self, gen: int, message: str) -> None:
        if gen != self._call_gen:
            return
        clean = (message or "Audio output failed.").strip()[:180]
        if clean == self._output_error:
            return
        self._output_error = clean
        self.toast("Speaker unavailable. Continuing with text only.", "warn")
        self.publish_state()

    def voice_event(self, gen: int, event) -> None:
        if gen != self._call_gen or not self._active:
            return
        if isinstance(event, TranscriptDelta):
            if not event.text:
                return
            rid = event.response_id or ""
            entry = self._bubbles.get(rid)
            if entry is None:
                self._finalize_partial_bubbles(interrupted=False)
                entry = self._add_entry("muse", "", final=False, response_id=event.response_id)
                self._bubbles[rid] = entry
            entry["text"] += event.text
            self.publish_state()
        elif isinstance(event, TranscriptDone):
            rid = event.response_id or ""
            entry = self._bubbles.get(rid)
            text = event.text or ""
            if entry is None:
                self._finalize_partial_bubbles(interrupted=False)
                if text:
                    entry = self._add_entry("muse", text, final=True, response_id=event.response_id)
                    self._bubbles[rid] = entry
            else:
                if text:
                    entry["text"] = text
                entry["final"] = True
                if not entry["text"]:
                    self._remove_entry(entry)
                    self._bubbles.pop(rid, None)
            self.publish_state()
        elif isinstance(event, ResponseStarted):
            pass
        elif isinstance(event, ResponseDone):
            pass
        elif isinstance(event, AudioChunk):
            if event.pcm:
                tail = 0.25 if self.sim else 0.45
                until = time.monotonic() + len(event.pcm) / 48000.0 + tail
                if until > self._speaking_until:
                    self._speaking_until = until
                self._update_phase()
        elif isinstance(event, Working):
            self._working = bool(event.working)
            self._update_phase()
        elif isinstance(event, PlaybackFlushed):
            ids = {rid or "" for rid in event.response_ids}
            changed = False
            for key in list(self._bubbles):
                if key not in ids:
                    continue
                entry = self._bubbles.pop(key)
                if not any(existing is entry for existing in self.transcript):
                    continue
                if not entry["text"]:
                    self._remove_entry(entry)
                elif not entry["final"]:
                    entry["final"] = True
                    entry["interrupted"] = True
                changed = True
            if changed:
                self.publish_state()
        elif isinstance(event, InputSuppressed):
            pass

    # ------------------------------------------------------------------
    # User actions
    # ------------------------------------------------------------------
    def set_tab(self, tab: str) -> None:
        if tab not in TABS:
            raise SettingsError("unknown tab")
        changed = False
        if self.overlay is not None:
            self.overlay = None
            self.focus = None
            changed = True
        if tab != self.tab:
            self.tab = tab
            changed = True
        if changed:
            self.publish_state()

    def open_overlay(self, kind: str) -> None:
        if kind not in OVERLAY_DEFAULTS:
            raise SettingsError("unknown overlay")
        self.overlay = kind
        self.focus = OVERLAY_DEFAULTS[kind]
        self.publish_state()

    def close_overlay(self) -> None:
        if self.overlay is None:
            return
        self.overlay = None
        self.focus = None
        self.publish_state()

    def set_focus(self, focus_id: str | None) -> None:
        if focus_id is None:
            self.focus = None
            return
        if not isinstance(focus_id, str) or not 1 <= len(focus_id) <= 80:
            raise SettingsError("invalid focus id")
        allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:_.-"
        if any(ch not in allowed for ch in focus_id):
            raise SettingsError("invalid focus id")
        self.focus = focus_id

    def _save_settings(self) -> bool:
        try:
            self.store.save()
            return True
        except OSError as exc:
            log.warning("could not save settings: %s", exc)
            self.toast("Could not save settings.", "warn")
            return False

    def _setup_step(self) -> str:
        step = self.settings.onboarding_step
        return step if step in ONBOARDING_STEPS else "welcome"

    def _onboarding_snapshot(self) -> dict:
        step = self._setup_step()
        return {
            "complete": bool(self.settings.onboarding_complete),
            "step": step,
            "step_index": ONBOARDING_STEPS.index(step),
            "steps": list(ONBOARDING_STEPS),
            "total_steps": len(ONBOARDING_STEPS),
            "skipped_steps": list(self.settings.onboarding_skipped),
            "active": self.overlay == "setup",
        }

    def _set_setup_step(self, step: str) -> None:
        if step not in ONBOARDING_STEPS:
            raise SettingsError("unknown setup step")
        self.settings.onboarding_step = step
        self._save_settings()
        self.publish_state()

    def start_setup(self, step: str | None = None) -> str:
        if step is not None and step not in ONBOARDING_STEPS:
            raise SettingsError("unknown setup step")
        if step is not None:
            target = step
        elif self.settings.onboarding_complete:
            target = "welcome"
        else:
            target = self._setup_step()
        self.settings.onboarding_step = target
        self._save_settings()
        self.overlay = "setup"
        self.focus = OVERLAY_DEFAULTS["setup"]
        self.publish_state()
        return target

    def setup_next(self) -> None:
        current = self._setup_step()
        if current == "tour":
            self.setup_finish()
            return
        index = ONBOARDING_STEPS.index(current)
        self._set_setup_step(ONBOARDING_STEPS[index + 1])

    def setup_prev(self) -> None:
        index = ONBOARDING_STEPS.index(self._setup_step())
        if index == 0:
            return
        self._set_setup_step(ONBOARDING_STEPS[index - 1])

    def _finish_setup(self, skipped: str | None = None) -> None:
        if skipped and skipped not in self.settings.onboarding_skipped:
            self.settings.onboarding_skipped.append(skipped)
        self.settings.onboarding_complete = True
        self.settings.onboarding_step = "welcome"
        self._save_settings()
        self.overlay = None
        self.focus = None
        self.tab = "home"
        self.publish_state()
        self.toast("Setup complete. Replay the tour from Setup & help in Settings.")

    def setup_skip(self) -> None:
        current = self._setup_step()
        if current == "welcome":
            # "I'll explore first": close the guide and do not auto-open it again.
            self.settings.onboarding_complete = True
            self.settings.onboarding_step = "welcome"
            self._save_settings()
            self.overlay = None
            self.focus = None
            self.tab = "home"
            self.publish_state()
            self.toast("Setup guide closed. Run it any time from Setup & help in Settings.")
            return
        if current == "tour":
            self._finish_setup(skipped="tour")
            return
        if current not in self.settings.onboarding_skipped:
            self.settings.onboarding_skipped.append(current)
        next_step = ONBOARDING_STEPS[ONBOARDING_STEPS.index(current) + 1]
        self._set_setup_step(next_step)

    def setup_finish(self) -> None:
        self._finish_setup()

    def _apply_transient_mute(self, muted: bool) -> None:
        """Change live mute for a hold gesture without touching saved settings."""
        self.mic.muted = bool(muted)
        self._publish_meter(force=True)
        self.publish_state()

    def set_mute(self, muted: bool) -> None:
        muted = bool(muted)
        self.mic.muted = muted
        if self.settings.mic_muted != muted:
            self.settings.mic_muted = muted
            try:
                self.store.save()
            except OSError as exc:
                log.warning("could not save mute setting: %s", exc)
        self._publish_meter(force=True)
        self.publish_state()

    def toggle_mute(self) -> None:
        self.set_mute(not self.mic.muted)

    def update_setting(self, key: str, value: object) -> object:
        if key == "output_volume":
            clean_volume = validate_setting("output_volume", value)
            choice = (
                {"kind": "sim"}
                if self.sim
                else resolve_output(self.settings.output_device, self._output_devices())
            )
            setting_key, _volume_class, _volume = self._volume_setting_for(choice)
            if setting_key is None:
                raise SettingsError("Connect a speaker before changing the volume.")
            clean = self.store.update(setting_key, clean_volume)
            self.publish_state()
            return clean
        clean = self.store.update(key, value)
        if key == "mic_gain_db":
            self.mic.set_gain_db(float(clean))
        if key == "output_device":
            self._output_error = None
            self._cancel_speaker_test("Speaker test stopped.")
            self._cancel_auto_reconnect()
            if not self.sim and is_bluetooth_output(clean):
                mac = mac_from_output_id(clean)
                if mac is not None and not self._bluetooth_is_connected(mac):
                    if self._active:
                        self.toast("End the conversation before connecting a Bluetooth speaker.", "warn")
                    else:
                        ok, message = self.bluetooth.connect(mac)
                        if not ok and message:
                            self.toast(message, "warn")
        if key in ("wake_word_enabled", "wake_sensitivity"):
            self._spawn(self._wake_reconfigure())
        self.publish_state()
        return clean

    async def start_pairing(self, force: bool = False) -> tuple[bool, str | None]:
        if self._active:
            message = "End the conversation before pairing."
            self.toast(message, "warn")
            return False, message
        if not self.sim and self.bluetooth.is_busy():
            message = "Finish the Bluetooth speaker setup first."
            self.toast(message, "warn")
            return False, message
        ok, message = self.pairing.start(force)
        self.publish_state()
        return ok, message

    async def start_bluetooth_scan(self) -> tuple[bool, str | None]:
        if self._active:
            message = "End the conversation before scanning for Bluetooth speakers."
            self.toast(message, "warn")
            return False, message
        if self.pairing.is_open() or self.pairing.is_busy():
            message = "Muse pairing is open. Finish pairing first."
            self.toast(message, "warn")
            return False, message
        ok, message = self.bluetooth.start_scan()
        self.publish_state()
        return ok, message

    async def connect_bluetooth(self, mac: object) -> tuple[bool, str | None]:
        clean = normalize_mac(mac)
        if clean is None:
            return False, "That is not a valid Bluetooth address."
        if self._active:
            message = "End the conversation before changing Bluetooth audio."
            self.toast(message, "warn")
            return False, message
        if self.pairing.is_open() or self.pairing.is_busy():
            message = "Muse pairing is open. Finish pairing first."
            self.toast(message, "warn")
            return False, message
        self._cancel_auto_reconnect()
        await self._stop_speaker_test("Speaker test stopped.")
        ok, message = self.bluetooth.connect(clean)
        if not ok and message:
            self.toast(message, "warn")
        self.publish_state()
        return ok, message

    async def disconnect_bluetooth(self, mac: object) -> tuple[bool, str | None]:
        clean = normalize_mac(mac)
        if clean is None:
            return False, "That is not a valid Bluetooth address."
        if self._active:
            message = "End the conversation before changing Bluetooth audio."
            self.toast(message, "warn")
            return False, message
        if self.pairing.is_open() or self.pairing.is_busy():
            message = "Muse pairing is open. Finish pairing first."
            self.toast(message, "warn")
            return False, message
        self._cancel_auto_reconnect()
        await self._stop_speaker_test("Speaker test stopped.")
        ok, message = self.bluetooth.disconnect(clean)
        if not ok and message:
            self.toast(message, "warn")
        self.publish_state()
        return ok, message

    def stop_bluetooth_scan(self) -> tuple[bool, str | None]:
        if self._active:
            message = "End the conversation before scanning for Bluetooth speakers."
            self.toast(message, "warn")
            return False, message
        ok, message = self.bluetooth.stop_scan()
        if not ok and message:
            self.toast(message, "warn")
        self.publish_state()
        return ok, message

    async def forget_bluetooth(self, mac: object) -> tuple[bool, str | None]:
        clean = normalize_mac(mac)
        if clean is None:
            return False, "That is not a valid Bluetooth address."
        if self._active:
            message = "End the conversation before changing Bluetooth audio."
            self.toast(message, "warn")
            return False, message
        if self.pairing.is_open() or self.pairing.is_busy():
            message = "Muse pairing is open. Finish pairing first."
            self.toast(message, "warn")
            return False, message
        self._cancel_auto_reconnect()
        await self._stop_speaker_test("Speaker test stopped.")
        ok, message = self.bluetooth.forget(clean)
        if not ok and message:
            self.toast(message, "warn")
        self.publish_state()
        return ok, message

    def rename_bluetooth(self, mac: object, name: object) -> str:
        clean = normalize_mac(mac)
        if clean is None:
            raise SettingsError("That is not a valid Bluetooth address.")
        if not isinstance(name, str):
            raise SettingsError("Speaker name must be text.")
        alias = " ".join(name.split())
        if len(alias) > 40:
            raise SettingsError("Speaker name must be 40 characters or fewer.")
        aliases = dict(self.settings.bluetooth_aliases)
        if alias:
            aliases[clean] = alias
        else:
            aliases.pop(clean, None)
        previous = self.settings.bluetooth_aliases
        self.settings.bluetooth_aliases = aliases
        if not self._save_settings():
            self.settings.bluetooth_aliases = previous
            raise SettingsError("Could not save the speaker name.")
        self.publish_state()
        self.toast(f"Renamed speaker to {alias}." if alias else "Speaker name reset.")
        return alias

    def refresh_devices(self) -> None:
        if not self.sim:
            self._devices = list_playback_devices()
            refresh = getattr(self.bluetooth, "refresh", None)
            if callable(refresh):
                refresh()
        self.refresh_muse_status()
        self.publish_state()
        self.toast("Speaker list refreshed.")

    def _set_speaker_test(
        self,
        *,
        active: bool,
        status: str,
        message: str,
        route: str | None = None,
        volume: int | None = None,
    ) -> None:
        self._speaker_test = {
            "active": bool(active),
            "status": status,
            "message": message,
            "route": route,
            "volume": volume,
            "at": time.time(),
        }

    def _reset_speaker_test(self) -> None:
        if self._speaker_test_task is not None and not self._speaker_test_task.done():
            return
        self._speaker_test = {
            "active": False,
            "status": "idle",
            "message": "",
            "route": None,
            "volume": None,
            "at": time.time(),
        }

    def _cancel_speaker_test(self, message: str = "Speaker test stopped.") -> None:
        task = self._speaker_test_task
        if task is None or task.done():
            self._speaker_test_task = None
            self._reset_speaker_test()
            return
        self._speaker_test_gen += 1
        task.cancel()
        self._speaker_test_task = None
        self._set_speaker_test(
            active=False,
            status="stopped",
            message=message,
            route=self._speaker_test.get("route"),
            volume=self._speaker_test.get("volume"),
        )

    async def _stop_speaker_test(self, message: str = "Speaker test stopped.") -> None:
        task = self._speaker_test_task
        if task is None or task.done():
            self._speaker_test_task = None
            self._reset_speaker_test()
            return
        self._speaker_test_gen += 1
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        self._speaker_test_task = None
        self._set_speaker_test(
            active=False,
            status="stopped",
            message=message,
            route=self._speaker_test.get("route"),
            volume=self._speaker_test.get("volume"),
        )

    @staticmethod
    def _speaker_output_failure(output) -> str | None:
        if getattr(output, "failed", False):
            return str(getattr(output, "error", None) or "Audio output failed.")
        return None

    async def test_speaker(self) -> tuple[bool, str | None]:
        if self._active:
            message = "End the conversation before testing the speaker."
            self.toast(message, "warn")
            return False, message
        if self._speaker_test_task is not None and not self._speaker_test_task.done():
            return False, "Speaker test is already playing."
        if self.sim:
            choice = {"kind": "sim"}
        else:
            choice = resolve_output(self.settings.output_device, self._output_devices())
        _setting_key, volume_class, volume = self._volume_setting_for(choice)
        if volume_class is None:
            message = "Captions only — connect a speaker."
            self._set_speaker_test(
                active=False,
                status="captions",
                message=message,
                route=None,
                volume=None,
            )
            self.publish_state()
            self.toast(message, "info")
            return False, message
        label = choice.get("label") or choice.get("id") or "Speaker"
        self._speaker_test_gen += 1
        gen = self._speaker_test_gen
        self._set_speaker_test(
            active=True,
            status="playing",
            message=f"Playing test chime on {label} at {volume}%.",
            route=label,
            volume=int(volume),
        )
        self._speaker_test_task = self._spawn(
            self._run_speaker_test(gen, choice, label, int(volume))
        )
        self.publish_state()
        return True, None

    async def _run_speaker_test(self, gen: int, choice: dict, label: str, volume: int) -> None:
        output = None
        status = "ok"
        message = f"Speaker ready on {label} at {volume}%."
        try:
            output = self._output_factory(choice)
            await asyncio.to_thread(output.start)
            failure = self._speaker_output_failure(output)
            if failure:
                raise RuntimeError(failure)
            pcm = generate_test_tone(self.speaker_test_seconds, volume)
            for offset in range(0, len(pcm), FRAME_BYTES):
                chunk = pcm[offset:offset + FRAME_BYTES]
                await asyncio.to_thread(output.write, chunk)
                failure = self._speaker_output_failure(output)
                if failure:
                    raise RuntimeError(failure)
                await asyncio.sleep(FRAME_SECONDS)
            await asyncio.sleep(getattr(output, "output_latency", 0.0))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            detail = (str(exc).strip() or type(exc).__name__).rstrip(".")
            status = "error"
            message = f"Speaker test failed: {detail[:140]}. Captions stay on."
        finally:
            if output is not None:
                try:
                    await asyncio.to_thread(output.close)
                except Exception:
                    log.warning("could not close speaker test output", exc_info=True)
        if gen != self._speaker_test_gen:
            return
        if status == "ok":
            self._set_speaker_test(
                active=False, status="ok", message=message, route=label, volume=volume
            )
            self.publish_state()
            self.toast(message, "info")
            log.info("speaker test ok on %s at %s%%", label, volume)
        else:
            self._set_speaker_test(
                active=False, status="error", message=message, route=label, volume=volume
            )
            self.publish_state()
            self.toast(message, "warn")
            log.warning("speaker test failed on %s: %s", label, message)

    def refresh_muse_status(self) -> bool:
        new = read_muse_status(self.sim)
        if new != self._muse:
            self._muse = new
            return True
        return False

    def _pairing_changed(self) -> None:
        self.refresh_muse_status()
        self.publish_state()

    def _record_gesture(self, name: str, value: int | None, gesture: str, hold_ms: int) -> None:
        entry: dict = {
            "key": name,
            "gesture": gesture,
            "hold_ms": max(0, int(hold_ms)),
            "at": round(time.time(), 3),
        }
        if value is not None:
            entry["value"] = value
        self._last_gesture = entry

    @staticmethod
    def _key_id(name: str, value: int | None) -> str:
        return f"{name}:{value}" if name == "preset" else name

    async def _long_timer(self, key_id: str) -> None:
        try:
            await asyncio.sleep(self.long_press_s)
        except asyncio.CancelledError:
            return
        info = self._keys_down.get(key_id)
        if info is None or info["fired"]:
            return
        info["fired"] = True
        try:
            await self._long_action(info["name"], info["value"], info)
        except Exception:
            log.exception("long-press action failed for %s", key_id)

    async def _key_down(self, key_id: str, name: str, value: int | None) -> None:
        if key_id in self._keys_down:
            return
        info = {
            "name": name,
            "value": value,
            "started": time.monotonic(),
            "fired": False,
            "mute_prev": None,
            "mute_transient": False,
        }
        if name == "mute" and self._active:
            prev = bool(self.settings.mic_muted)
            info["mute_prev"] = prev
            info["mute_transient"] = True
            self._apply_transient_mute(not prev)
        self._keys_down[key_id] = info
        self._key_timers[key_id] = asyncio.create_task(
            self._long_timer(key_id), name=f"musething-key-{key_id}"
        )

    async def _key_up(self, key_id: str) -> None:
        info = self._keys_down.pop(key_id, None)
        if info is None:
            return
        timer = self._key_timers.pop(key_id, None)
        if timer is not None:
            timer.cancel()
        hold_ms = int(round((time.monotonic() - info["started"]) * 1000))
        name = info["name"]
        value = info["value"]
        fired = bool(info["fired"])
        if info["mute_transient"]:
            prev = bool(info["mute_prev"])
            if fired:
                self._record_gesture(name, value, "long", hold_ms)
                self._apply_transient_mute(prev)
            else:
                self._record_gesture(name, value, "short", hold_ms)
                self.set_mute(not prev)
            return
        if fired:
            self._record_gesture(name, value, "long", hold_ms)
            self.publish_state()
            return
        self._record_gesture(name, value, "short", hold_ms)
        await self._short_action(name, value)

    async def _select(self, *, short: bool) -> None:
        if self.overlay == "ambient":
            self.close_overlay()
            return
        if self.overlay is not None:
            self.hub.publish({"type": "input", "action": "activate", "id": self.focus})
            return
        if short and self.tab == "settings":
            if self._active and self.focus not in CALL_FOCUS_IDS:
                await self.end_call("user")
                return
            self.hub.publish({"type": "input", "action": "activate", "id": self.focus})
            return
        await self.toggle_call()

    async def _short_action(self, name: str, value: int | None) -> None:
        if name == "select":
            await self._select(short=True)
        elif name == "back":
            if self.overlay is not None:
                self.close_overlay()
            elif self._active:
                await self.end_call("user")
            elif self.tab != "home":
                self.set_tab("home")
        elif name == "mute":
            self.toggle_mute()
        elif name == "preset" and value is not None:
            self.set_tab(TABS[value - 1])

    async def _long_action(self, name: str, value: int | None, info: dict) -> None:
        if name == "preset":
            if value == 1:
                self.open_overlay("quick-actions")
            elif value == 2:
                self.set_tab("chat")
                self.hub.publish({"type": "input", "action": "jump-latest"})
            elif value == 3:
                if self.overlay == "ambient":
                    self.close_overlay()
                else:
                    self.open_overlay("ambient")
            elif value == 4:
                self.open_overlay("quick-settings")
        elif name == "select":
            await self._select(short=False)
        elif name == "back":
            changed = self.overlay is not None or self.tab != "home"
            self.overlay = None
            self.focus = None
            self.tab = "home"
            if changed:
                self.publish_state()
        elif name == "mute":
            if not info.get("mute_transient"):
                self.open_overlay("quick-settings")

    async def handle_input(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        etype = event.get("type")
        if etype == "wheel":
            delta = event.get("delta")
            if isinstance(delta, bool) or not isinstance(delta, int):
                return
            delta = max(-4, min(4, delta))
            if self.overlay == "ambient":
                self.close_overlay()
                return
            if delta:
                self.hub.publish({"type": "input", "action": "wheel", "delta": delta})
        elif etype == "key":
            name = event.get("name")
            value = event.get("value")
            if name not in ("select", "back", "mute", "preset"):
                return
            if name == "preset":
                if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 4:
                    return
            else:
                value = None
            phase = event.get("phase")
            key_id = self._key_id(name, value)
            if phase == "down":
                # Any key wakes Ambient mode. Swallow that first press.
                if self.overlay == "ambient":
                    self.close_overlay()
                    return
                await self._key_down(key_id, name, value)
            elif phase == "up":
                await self._key_up(key_id)
            elif phase is None:
                # Backward-compatible tap for older callers and tests.
                self._record_gesture(name, value, "short", 0)
                await self._short_action(name, value)
            # Repeated key-down events are intentionally ignored until release.

    # ------------------------------------------------------------------
    # Telemetry loop and snapshot
    # ------------------------------------------------------------------
    async def _ticker(self) -> None:
        last_sys = time.monotonic()
        last_muse = time.monotonic()
        last_bt = time.monotonic()
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            phase = self._phase()
            if phase != self._last_phase:
                self._last_phase = phase
                self.publish_state()
            self._publish_meter()
            if now - last_sys >= 5.0:
                last_sys = now
                self._system = read_system()
                if not self.sim:
                    devices = list_playback_devices()
                    if devices != self._devices:
                        self._devices = devices
                self.publish_state()
            if now - last_muse >= 10.0:
                last_muse = now
                if self.refresh_muse_status():
                    self.publish_state()
            if now - last_bt >= 15.0:
                last_bt = now
                if not self.sim and not (
                    self.pairing.is_open() or self.pairing.is_busy()
                ):
                    self.bluetooth.refresh()
            if self.pairing.is_open() and now - self._last_pair_publish >= 1.0:
                self._last_pair_publish = now
                self.publish_state()

    def snapshot(self) -> dict:
        now_epoch = time.time()
        now_mono = time.monotonic()
        phase = self._phase()
        mic_meter = self.mic.meter()
        volumes = {
            "bluetooth": int(self.settings.volume_bluetooth),
            "device": int(self.settings.volume_device),
        }
        test_snapshot = dict(self._speaker_test)
        if self.sim:
            mic_info = {
                "kind": self.mic.kind,
                "device": "Simulator",
                "channels": 1,
                "rate": 24000,
                "gain_db": 0.0,
                "available": True,
            }
            output = {
                "selected": "none",
                "resolved": None,
                "kind": "sim",
                "label": "Simulator (no speaker)",
                "error": self._output_error,
                "text_only": True,
                "connected": None,
                "offline": False,
                "offline_kind": None,
                "volume_class": None,
                "volume": None,
                "volumes": dict(volumes),
                "test": test_snapshot,
                "devices": [],
            }
        else:
            mic_info = {
                "kind": self.mic.kind,
                "device": self.settings.mic_device,
                "channels": self.settings.mic_channels,
                "rate": self.settings.mic_rate,
                "gain_db": self.settings.mic_gain_db,
                "available": self.mic.available,
            }
            devices = self._output_devices()
            choice = resolve_output(self.settings.output_device, devices)
            kind = choice.get("kind")
            disconnected_bt = kind == "bluetooth" and not choice.get("connected")
            disconnected_device = (
                kind == "device" and choice.get("connected") is False
            )
            offline = disconnected_bt or disconnected_device
            _setting_key, volume_class, volume = self._volume_setting_for(choice)
            output = {
                "selected": self.settings.output_device,
                "resolved": choice.get("id"),
                "kind": kind,
                "label": (
                    "Text only" if offline else choice.get("label")
                ),
                "error": self._output_error,
                "text_only": (
                    kind == "none"
                    or offline
                    or bool(self._output_error)
                ),
                "connected": (
                    bool(choice.get("connected"))
                    if kind in ("bluetooth", "device") else None
                ),
                "offline": offline,
                "offline_kind": (
                    "bluetooth" if disconnected_bt else ("usb" if disconnected_device else None)
                ),
                "volume_class": volume_class,
                "volume": volume,
                "volumes": dict(volumes),
                "test": test_snapshot,
                "devices": [
                    {
                        key: device[key]
                        for key in ("id", "label", "kind", "mac", "paired", "connected")
                        if key in device
                    }
                    for device in devices
                ],
            }
        network = self.net.snapshot() if self.net is not None else dict(self._network_initial)
        input_info = {
            "mode": "sim" if self.sim else "evdev",
            "devices": self._input.snapshot() if self._input is not None else [],
            "held": sorted(self._keys_down.keys()),
            "last_gesture": dict(self._last_gesture) if self._last_gesture is not None else None,
        }
        system = dict(self._system)
        if self.sim:
            system["model"] = "Simulator"
        call = {
            "active": self._active,
            "starting": self._active and not self._ready,
            "ready": self._ready,
            "phase": phase,
            "muted": bool(self.mic.muted),
            "working": self._working,
            "reason": self._reason,
            "reason_text": describe_end_reason(self._reason) if self._reason else None,
            "error": self._error,
            "error_code": self._error_code,
            "started_at": self._started_at,
            "ready_at": self._ready_at,
            "ended_at": self._ended_at,
            "elapsed_s": (
                round(max(0.0, now_epoch - self._started_at), 1)
                if self._active and self._started_at else None
            ),
        }
        wake_state = self._wake_public_state()
        wake = {
            "enabled": bool(self.settings.wake_word_enabled),
            "state": wake_state,
            "problem": None if wake_state == "off" else self._wake_problem,
            "sensitivity": self.settings.wake_sensitivity,
            "label": wakeword_support.WAKE_WORD_LABEL,
            "speech_timeout_s": wakeword_support.WAKE_SPEECH_TIMEOUT_S,
        }
        bluetooth = self.bluetooth.snapshot()
        decorated_devices = []
        for device in bluetooth.get("devices", []):
            entry = dict(device)
            alias = self.settings.bluetooth_aliases.get(normalize_mac(entry.get("mac")) or "")
            if alias:
                entry["alias"] = alias
                entry["name"] = alias
                entry["label"] = f"{alias} (Bluetooth)"
            decorated_devices.append(entry)
        bluetooth["devices"] = decorated_devices
        return {
            "service": "musething",
            "version": __version__,
            "mode": "sim" if self.sim else "device",
            "sim": self.sim,
            "now": now_epoch,
            "uptime_s": round(now_mono - self.started_mono, 1),
            "tab": self.tab,
            "ui": {
                "overlay": self.overlay,
                "focus": self.focus,
                "stack": [self.overlay] if self.overlay is not None else [],
            },
            "onboarding": self._onboarding_snapshot(),
            "call": call,
            "muse": dict(self._muse),
            "pairing": {**self.pairing.snapshot(), "simulated": self.sim},
            "wake": wake,
            "bluetooth": bluetooth,
            "audio": {
                "mic": {**mic_meter, **mic_info},
                "output": output,
                "muted": bool(self.mic.muted),
            },
            "input": input_info,
            "network": network,
            "system": system,
            "settings": {
                "mic_gain_db": self.settings.mic_gain_db,
                "mic_threshold": self.settings.mic_threshold,
                "idle_timeout_s": self.settings.idle_timeout_s,
                "overall_timeout_s": self.settings.overall_timeout_s,
                "wake_word_enabled": self.settings.wake_word_enabled,
                "wake_sensitivity": self.settings.wake_sensitivity,
                "output_device": self.settings.output_device,
                "volume_bluetooth": self.settings.volume_bluetooth,
                "volume_device": self.settings.volume_device,
                "bluetooth_aliases": dict(self.settings.bluetooth_aliases),
                "last_bluetooth_mac": self.settings.last_bluetooth_mac,
            },
            "choices": CHOICES,
            "transcript": [dict(entry) for entry in self.transcript],
            "last_reply": self._last_reply(),
            "caption": self._caption(phase),
        }

