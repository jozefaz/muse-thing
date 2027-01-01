"""Muse voice backends, pairing, and SDK status.

The real backend follows the same session construction as the official
``musegadget voice-call`` CLI and the user's phone bridge: load the saved
pairing, look up the leased VM, open a voice-only Noise LinkSession, then run
``VoiceCall`` with live microphone frames and a playback output.

The simulator backend needs no SDK, no network, and no hardware.  It drives the
same event path so the faceplate can be developed and tested on a laptop.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass

from .audio import list_playback_devices, make_output, resolve_output
from .settings import Settings
from .wakeword import WAKE_SPEECH_TIMEOUT_S, wake_call_options

log = logging.getLogger("musething.voice")

PAIR_WINDOW_S = 300


class VoiceError(Exception):
    """A voice call could not start or continue, with a UI-friendly reason."""

    def __init__(self, message: str, code: str = "error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


# ---------------------------------------------------------------------------
# Normalized voice events (independent of the SDK's classes)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResponseStarted:
    response_id: str | None = None


@dataclass(frozen=True)
class TranscriptDelta:
    response_id: str | None
    text: str


@dataclass(frozen=True)
class TranscriptDone:
    response_id: str | None
    text: str


@dataclass(frozen=True)
class ResponseDone:
    response_id: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class AudioChunk:
    response_id: str | None
    offset: int
    pcm: bytes


@dataclass(frozen=True)
class Working:
    working: bool


@dataclass(frozen=True)
class InputSuppressed:
    pass


@dataclass(frozen=True)
class PlaybackFlushed:
    response_ids: tuple = ()


VoiceEvent = (
    ResponseStarted | TranscriptDelta | TranscriptDone | ResponseDone
    | AudioChunk | Working | InputSuppressed | PlaybackFlushed
)


def convert_sdk_event(event) -> VoiceEvent | None:
    """Convert an SDK VoiceCall event into a normalized event by class name."""
    kind = type(event).__name__
    if kind == "TranscriptDelta":
        text = getattr(event, "text", "")
        return TranscriptDelta(getattr(event, "response_id", None), text if isinstance(text, str) else "")
    if kind == "TranscriptDone":
        text = getattr(event, "text", "")
        return TranscriptDone(getattr(event, "response_id", None), text if isinstance(text, str) else "")
    if kind == "ResponseStarted":
        return ResponseStarted(getattr(event, "response_id", None))
    if kind == "ResponseDone":
        return ResponseDone(
            getattr(event, "response_id", None),
            getattr(event, "status", None),
        )
    if kind == "AudioChunk":
        pcm = getattr(event, "pcm", b"")
        return AudioChunk(
            getattr(event, "response_id", None),
            int(getattr(event, "offset", 0) or 0),
            bytes(pcm) if isinstance(pcm, (bytes, bytearray)) else b"",
        )
    if kind == "Working":
        return Working(bool(getattr(event, "working", False)))
    if kind == "InputSuppressed":
        return InputSuppressed()
    if kind == "PlaybackFlushed":
        ids = getattr(event, "response_ids", ()) or ()
        return PlaybackFlushed(tuple(ids))
    return None


class CallHooks:
    """Callbacks a backend uses to talk to the daemon for one call generation."""

    def __init__(self, target, generation: int) -> None:
        self.target = target
        self.generation = generation

    def ready(self) -> None:
        self.target.call_ready(self.generation)

    def emit(self, event: VoiceEvent) -> None:
        self.target.voice_event(self.generation, event)

    def output_failed(self, message: str) -> None:
        self.target.output_failed(self.generation, message)


# ---------------------------------------------------------------------------
# Muse SDK status and pairing
# ---------------------------------------------------------------------------


def read_muse_status(sim: bool = False) -> dict:
    """Read pairing status without exposing tokens or secrets."""
    if sim:
        return {
            "available": True,
            "paired": True,
            "state": "simulated",
            "node_id": "demo-000001",
            "ble_name": "MuseGadgetDEMO",
            "sdk_token_present": True,
            "sdk_token_problem": None,
            "problem": None,
            "sdk_version": "simulator",
            "simulated": True,
        }
    status = {
        "available": False,
        "paired": False,
        "state": "unavailable",
        "node_id": None,
        "ble_name": None,
        "sdk_token_present": False,
        "sdk_token_problem": None,
        "problem": None,
        "sdk_version": None,
        "simulated": False,
    }
    try:
        from musegadget import __version__ as sdk_version, config, identity
    except Exception as exc:
        status["problem"] = f"Muse SDK is not installed ({type(exc).__name__})."
        return status
    status["available"] = True
    status["sdk_version"] = sdk_version
    try:
        token = config.sdk_token()
        status["sdk_token_present"] = bool(token)
    except ValueError as exc:
        status["sdk_token_problem"] = str(exc)
    except Exception as exc:
        status["sdk_token_problem"] = f"Could not read the SDK token ({type(exc).__name__})."
    ident = None
    try:
        ident = identity.load_or_create()
        status["ble_name"] = ident.ble_name
    except Exception as exc:
        log.warning("could not read device identity: %s", exc)
    try:
        state, pairing = config.pairing_state()
    except Exception as exc:
        status["problem"] = f"Could not read the pairing ({type(exc).__name__})."
        return status
    node_id = None
    if ident is not None and pairing:
        try:
            node_id = ident.paired_node_id(pairing)
        except Exception:
            node_id = None
    status["state"] = str(state)
    status["node_id"] = node_id
    paired = (
        state in (config.VALID, config.INVALID)
        and bool(pairing)
        and bool(pairing.get("access_token"))
        and node_id is not None
    )
    status["paired"] = paired
    problem = None
    if state == config.REJECTED:
        problem = "Muse removed this device. Pair again to use it."
    elif state == config.UNCLEAR:
        problem = "Could not read the saved pairing. Try again."
    elif state == config.INVALID:
        try:
            problem = config.pairing_problem(pairing) or "The saved pairing is not usable. Pair again."
        except Exception:
            problem = "The saved pairing is not usable. Pair again."
    elif state == config.VALID and node_id is None:
        problem = "The saved pairing has no device id. Pair again."
    status["problem"] = problem
    return status


class PairingController:
    """Runs the official Bluetooth setup window in a worker thread."""

    def __init__(self, loop: asyncio.AbstractEventLoop, on_change, sim: bool = False) -> None:
        self.loop = loop
        self.on_change = on_change
        self.sim = sim
        self._open = False
        self._busy = False
        self._ble_name: str | None = None
        self._deadline = 0.0
        self._timeout_s = PAIR_WINDOW_S
        self._has_token = False
        self._last_outcome: str | None = None
        self._last_message: str | None = (
            "Simulator mode: no Bluetooth pairing is needed." if sim else None
        )
        self._error: str | None = None
        self._thread = None

    def snapshot(self) -> dict:
        now = time.monotonic()
        seconds_left = None
        if self._open:
            seconds_left = max(0, int(round(self._deadline - now)))
        return {
            "open": self._open,
            "busy": self._busy,
            "ble_name": self._ble_name,
            "seconds_left": seconds_left,
            "timeout_s": self._timeout_s,
            "has_sdk_token": self._has_token,
            "last_outcome": self._last_outcome,
            "last_message": self._last_message,
            "error": self._error,
        }

    def is_open(self) -> bool:
        return self._open

    def is_busy(self) -> bool:
        return self._busy

    def _schedule(self, func, *args) -> None:
        if self.loop.is_closed():
            return
        try:
            self.loop.call_soon_threadsafe(func, *args)
        except RuntimeError:
            pass

    def _changed(self) -> None:
        try:
            self.on_change()
        except Exception:
            log.exception("pairing change callback raised")

    def start(self, force: bool = False) -> tuple[bool, str | None]:
        if self.sim:
            return False, "Pairing is simulated in demo mode."
        if self._open or self._busy:
            return False, "Pairing is already open."
        if self._thread is not None and self._thread.is_alive():
            return False, "Pairing is already open."
        try:
            from musegadget import config
        except Exception as exc:
            message = f"Muse SDK is not installed ({type(exc).__name__})."
            self._error = message
            self._changed()
            return False, message
        try:
            token = config.sdk_token()
        except ValueError as exc:
            self._error = str(exc)
            self._changed()
            return False, str(exc)
        except Exception as exc:
            message = f"Could not read the SDK token ({type(exc).__name__})."
            self._error = message
            self._changed()
            return False, message
        if not token:
            message = "No SDK token yet. Run musething-setup --sdk-token on the device first."
            self._error = message
            self._changed()
            return False, message
        self._error = None
        self._last_message = None
        self._last_outcome = None
        self._busy = True
        self._has_token = True
        self._timeout_s = PAIR_WINDOW_S
        self._changed()
        import threading

        self._thread = threading.Thread(
            target=self._run, args=(bool(force),), name="musething-pairing", daemon=True
        )
        self._thread.start()
        return True, None

    def _run(self, force: bool) -> None:
        outcome: str | None = None
        problem: str | None = None
        message: str | None = None
        error: str | None = None
        try:
            from musegadget.pair import PairOutcome, SetupWindow, pair

            def on_open(window: SetupWindow) -> None:
                self._schedule(
                    self._opened,
                    window.ble_name,
                    int(window.timeout_s),
                    bool(window.has_sdk_token),
                )

            result = pair(on_open=on_open, force=force, timeout_s=PAIR_WINDOW_S)
            outcome = getattr(result.outcome, "value", str(result.outcome))
            if result.outcome == PairOutcome.PAIRED:
                message = "Paired with Muse."
            elif result.outcome == PairOutcome.ALREADY_PAIRED:
                message = "This device is already paired."
            elif result.outcome == PairOutcome.INVALID_SDK_TOKEN:
                problem = result.sdk_token_problem or "The SDK token was rejected."
                message = f"Pairing failed: {problem}"
            elif result.outcome == PairOutcome.WINDOW_CLOSED:
                message = "Pairing window closed without pairing."
            else:
                message = f"Pairing ended: {outcome}."
        except ImportError as exc:
            log.warning("pairing support missing: %s", exc)
            error = "Bluetooth pairing support is missing on this image."
        except Exception as exc:
            name = type(exc).__name__
            detail = str(exc).strip()
            if name == "BluetoothUnavailable":
                error = detail or "Bluetooth is not available."
            else:
                log.exception("pairing failed")
                error = f"Pairing failed ({name}): {detail[:160]}" if detail else f"Pairing failed ({name})."
        finally:
            self._schedule(self._finished, outcome, problem, message, error)

    def _opened(self, ble_name: str, timeout_s: int, has_token: bool) -> None:
        self._open = True
        self._busy = True
        self._ble_name = ble_name
        self._timeout_s = timeout_s
        self._deadline = time.monotonic() + timeout_s
        self._has_token = has_token
        self._changed()

    def _finished(
        self,
        outcome: str | None,
        problem: str | None,
        message: str | None,
        error: str | None,
    ) -> None:
        self._open = False
        self._busy = False
        self._deadline = 0.0
        self._last_outcome = outcome
        self._last_message = message
        self._error = error
        if problem:
            self._last_message = message
        self._changed()


# ---------------------------------------------------------------------------
# Real Muse backend
# ---------------------------------------------------------------------------


class RealMuseBackend:
    """Voice calls through the official Muse Gadget SDK."""

    name = "muse"
    sim = False

    def __init__(self, output_devices=None) -> None:
        # The daemon passes a provider that includes connected Bluetooth
        # outputs.  Tests and standalone use get ALSA playback devices only.
        self._output_devices = output_devices or list_playback_devices

    async def run(
        self, *, mic, settings: Settings, hooks: CallHooks, wake_input=None
    ) -> str:
        try:
            from musegadget import __version__ as sdk_version, config, identity, muse_api
            from musegadget import server_hosts, tls
            from musegadget.link_client import DeviceDescription, LinkSession, Outcome
            from musegadget.voice_call import TRANSPORT_READY_TIMEOUT_S, VoiceCall
        except Exception as exc:
            raise VoiceError(
                "Muse SDK is not installed on this device. Rebuild the image with the musegadget package.",
                "sdk_missing",
            ) from exc

        # WebSocket debug logs include the Authorization header. Never enable them.
        logging.getLogger("websockets").setLevel(logging.WARNING)

        try:
            tls.client_context()
        except Exception as exc:
            raise VoiceError(f"TLS trust store check failed: {exc}", "tls") from exc

        try:
            state, pairing = config.pairing_state()
        except Exception as exc:
            raise VoiceError("Could not read the saved pairing. Try again.", "pairing") from exc
        if state == config.REJECTED:
            raise VoiceError("Muse removed this device. Pair again in Settings.", "rejected")
        if state == config.UNCLEAR:
            raise VoiceError("Could not read the saved pairing. Try again.", "unclear")
        if state not in (config.VALID, config.INVALID) or not pairing or not pairing.get("access_token"):
            raise VoiceError("Not paired yet. Add an SDK token and pair in Settings.", "not_paired")
        try:
            ident = identity.load_or_create()
            node_id = ident.paired_node_id(pairing)
        except Exception as exc:
            raise VoiceError("Could not read the device identity.", "pairing") from exc
        if node_id is None:
            raise VoiceError("The saved pairing has no device id. Pair again.", "pairing")

        try:
            vms, status = await asyncio.wait_for(
                asyncio.to_thread(
                    muse_api.fetch_vms_with_status,
                    pairing["access_token"],
                    muse_api.api_root(pairing.get("api_url_v2", "")),
                ),
                muse_api.FETCH_TIMEOUT_S,
            )
        except asyncio.TimeoutError as exc:
            raise VoiceError("Muse did not answer in time. Check the network connection.", "network") from exc
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise VoiceError(
                f"Could not reach Muse. Check the network connection ({type(exc).__name__}).",
                "network",
            ) from exc
        if status is None:
            raise VoiceError("Could not reach Muse. Check the network connection.", "network")
        if status != 200:
            if status in (401, 403):
                raise VoiceError(
                    f"Muse rejected the saved pairing (HTTP {status}). Pair again in Settings.",
                    "rejected",
                )
            raise VoiceError(f"Muse lookup failed (HTTP {status}). Try again.", "api")
        if not vms:
            raise VoiceError("No Muse is set up for this account. Open the Muse app and set up your Muse.", "no_vm")
        if len(vms) != 1:
            raise VoiceError(
                f"Expected one active Muse, found {len(vms)}. Keep one Muse active and try again.",
                "multiple_vm",
            )
        chosen = vms[0]
        try:
            owner = config.pairing_owner(pairing)
            session = LinkSession(
                noise_host=server_hosts.noise_host(pairing.get("noise_host")),
                vm_id=muse_api.vm_session_id(chosen),
                app_id="hatch-web",
                vm_auth_token=chosen.get("vm_auth_token"),
                register_device=False,
                device=DeviceDescription(node_id, "Muse Thing", sdk_version, {}),
                run_command=lambda *unused: {"ok": False, "error": "unsupported command"},
                owner_guard=lambda: config.pairing_is(owner),
            )
        except Exception as exc:
            raise VoiceError("Could not prepare the voice session. Pair again if this repeats.", "session") from exc

        stop = asyncio.Event()
        connection = asyncio.create_task(session.run(stop), name="musething-link")
        output = None
        try:
            try:
                await session.wait_transport_ready(TRANSPORT_READY_TIMEOUT_S)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # The session task reports why a connection failed (rejected
                # pairing, removed device, unreachable VM). Wait briefly for
                # it to finish so the user gets the right message.
                if not connection.done() and not isinstance(exc, TimeoutError):
                    await asyncio.wait({connection}, timeout=1.0)
                outcome = None
                if connection.done() and not connection.cancelled():
                    if connection.exception() is None:
                        outcome = connection.result()
                if outcome == Outcome.AUTH_REJECTED:
                    raise VoiceError(
                        "Muse rejected the saved pairing. Pair again in Settings.",
                        "rejected",
                    ) from exc
                if outcome == Outcome.UNPAIRED:
                    raise VoiceError(
                        "Muse removed this device. Pair again in Settings.",
                        "rejected",
                    ) from exc
                if outcome == Outcome.FORBIDDEN:
                    raise VoiceError(
                        "Muse refused the voice connection. Try again, or pair again.",
                        "forbidden",
                    ) from exc
                if outcome == Outcome.UNREACHABLE:
                    raise VoiceError(
                        "Your Muse is unreachable right now. Try again.",
                        "unreachable",
                    ) from exc
                raise VoiceError(
                    "Muse did not answer the voice connection. Try again.",
                    "transport",
                ) from exc

            choice = resolve_output(settings.output_device, self._output_devices())
            output = make_output(choice, on_fail=hooks.output_failed)
            output.start()

            def relay(event) -> None:
                converted = convert_sdk_event(event)
                if converted is not None:
                    hooks.emit(converted)

            call_options = dict(
                device_id=node_id,
                half_duplex=True,
                mic_threshold=int(settings.mic_threshold),
                idle_timeout=float(settings.idle_timeout_s),
                overall_timeout=float(settings.overall_timeout_s),
                on_event=relay,
            )
            if wake_input is not None:
                call_options.update(
                    wake_call_options(wake_input, WAKE_SPEECH_TIMEOUT_S)
                )
            call = VoiceCall(session, **call_options)

            async def watch_ready() -> None:
                try:
                    await call.ready.wait()
                except asyncio.CancelledError:
                    return
                hooks.ready()

            watcher = asyncio.create_task(watch_ready(), name="musething-ready")
            source = wake_input if wake_input is not None else mic.frames()
            try:
                try:
                    reason = await call.run(source, output, realtime_input=True)
                except Exception as exc:
                    # The SDK fails this call closed when wake-started capture
                    # outruns admission.  Return to listening when cleanup is OK.
                    if type(exc).__name__ != "WakeWordBacklogError":
                        raise
                    if getattr(call, "cleanup_cancelled", False):
                        raise asyncio.CancelledError from None
                    if getattr(call, "cleanup_error", None) is not None:
                        raise
                    return "wake_backlog"
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            return reason or "remote_end"
        finally:
            stop.set()
            try:
                await asyncio.wait_for(asyncio.shield(connection), 3.0)
            except BaseException:
                connection.cancel()
                await asyncio.gather(connection, return_exceptions=True)
            if output is not None:
                try:
                    output.close()
                except Exception:
                    log.exception("could not close audio output")


# ---------------------------------------------------------------------------
# Simulator backend (no SDK, no network, no hardware)
# ---------------------------------------------------------------------------

SIM_ANSWERS = (
    "Hi, I'm Muse. This is the demo voice on your Car Thing. Press the dial again when you want to hang up.",
    "I hear you through the microphone array. Turn the wheel to scroll, and press the dial to start or end a conversation.",
    "Your dashboard shows the network, audio, and system status. Open Settings to change the microphone gain or the audio output.",
    "Car Thing has no built-in speaker, so my words always show as live captions on the Avatar. Connect a USB audio output or a Bluetooth speaker in Settings for sound. The full transcript is always in Chat.",
)


class SimMuseBackend:
    """Scripted conversation so the whole faceplate works without hardware."""

    name = "sim"
    sim = True

    async def run(
        self, *, mic, settings: Settings, hooks: CallHooks, wake_input=None
    ) -> str:
        await asyncio.sleep(0.7)
        hooks.ready()
        turn = 0
        while True:
            # Wait for a simulated spoken turn; muted means Muse hears silence.
            await asyncio.sleep(1.5)
            while mic.muted:
                await asyncio.sleep(0.2)
            if mic.muted:
                continue
            hooks.emit(Working(True))
            await asyncio.sleep(0.8)
            response_id = f"demo-{turn}"
            hooks.emit(ResponseStarted(response_id))
            hooks.emit(Working(False))
            text = SIM_ANSWERS[turn % len(SIM_ANSWERS)]
            pieces = re.findall(r"\S+\s*", text) or [text]
            offset = 0
            pcm = b"\x00\x00" * 480  # 20 ms of silent PCM16; only drives the speaking state
            for piece in pieces:
                hooks.emit(TranscriptDelta(response_id, piece))
                hooks.emit(AudioChunk(response_id, offset, pcm))
                offset += 480
                await asyncio.sleep(0.075)
            hooks.emit(TranscriptDone(response_id, text))
            hooks.emit(ResponseDone(response_id, "completed"))
            turn += 1
            await asyncio.sleep(2.6)
