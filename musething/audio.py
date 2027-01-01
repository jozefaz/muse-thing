"""Audio pipeline for Muse Thing.

Microphones: the Car Thing exposes four PDM microphones as one ALSA capture
device (S32_LE, 4 channels, 16 kHz).  Frames are downmixed, scaled to PCM16,
resampled to the 24 kHz that Muse VoiceCall expects and cut into 40 ms frames.

Speaker: the Car Thing has no built-in audio output.  Reply PCM can play on a
USB DAC (or other ALSA playback device) or a Bluetooth A2DP speaker through
BlueALSA.  Both use ``aplay`` with a small pipe.  Otherwise, or if playback
fails, replies are text-only and captions remain the fallback.
"""

from __future__ import annotations

import asyncio
import fcntl
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from .bluetooth_audio import (
    bluealsa_device,
    is_bluetooth_output,
    mac_from_output_id,
)
from .settings import MIC_GAIN_CHOICES

log = logging.getLogger("musething.audio")

MIC_RATE = 16000
VOICE_RATE = 24000
FRAME_SAMPLES = 960  # 40 ms at 24 kHz
FRAME_BYTES = FRAME_SAMPLES * 2
SAMPLE_BYTES = 2  # PCM16 mono

# ALSA capture format proven on Car Thing hardware (bridgething).
DEFAULT_MIC_ARGS = ("-q", "-t", "raw", "-f", "S32_LE")


class MicError(Exception):
    """The microphone cannot start or stopped unexpectedly."""


def resolve_gain_db(value: float) -> float:
    """Snap a gain value to an allowed choice so a bad file cannot blow up ears."""
    value = float(value)
    return value if value in MIC_GAIN_CHOICES else 0.0


def level_from_dbfs(dbfs: float) -> float:
    """Map dBFS to a 0..1 meter value; -55 dBFS and below is empty."""
    return max(0.0, min(1.0, (dbfs + 55.0) / 45.0))


class Resampler16to24:
    """Streaming linear resampler from 16 kHz to 24 kHz (ratio 2:3).

    Input and output positions are tracked as integers, so a long call never
    drifts.  One input sample of look-ahead is kept between chunks.
    """

    SRC = MIC_RATE
    DST = VOICE_RATE

    def __init__(self) -> None:
        self._samples: list[float] = []
        self._start = 0
        self._out_index = 0
        self._prev = 0.0

    def _get(self, index: int) -> float:
        if index < self._start:
            return self._prev
        return self._samples[index - self._start]

    def feed(self, samples: list[float]) -> list[float]:
        if not samples:
            return []
        self._samples.extend(samples)
        out: list[float] = []
        end_index = self._start + len(self._samples) - 1
        while True:
            num = self._out_index * self.SRC
            index, rem = divmod(num, self.DST)
            if index + 1 > end_index:
                break
            a = self._get(index)
            b = self._get(index + 1)
            out.append(a + (b - a) * (rem / self.DST))
            self._out_index += 1
        next_index = (self._out_index * self.SRC) // self.DST
        if next_index > self._start:
            self._prev = self._get(next_index - 1)
            self._samples = self._samples[next_index - self._start:]
            self._start = next_index
        return out


class MicPipeline:
    """Convert interleaved S32_LE microphone frames into 24 kHz PCM16 mono."""

    def __init__(self, channels: int = 4, gain_db: float = 0.0) -> None:
        if channels < 1:
            raise ValueError("channels must be at least 1")
        self.channels = channels
        self.gain = 10.0 ** (resolve_gain_db(gain_db) / 20.0)
        self._frame = struct.Struct("<" + "i" * channels)
        self._resampler = Resampler16to24()
        self.rms = 0.0
        self.dbfs = -90.0

    def process(self, raw: bytes) -> bytes:
        """Consume raw S32_LE interleaved bytes and return PCM16LE 24 kHz bytes."""
        stride = 4 * self.channels
        usable = len(raw) - (len(raw) % stride)
        if usable <= 0:
            return b""
        mono: list[float] = []
        sum_sq = 0.0
        scale = 1.0 / (self.channels * 2147483648.0)
        for frame in self._frame.iter_unpack(raw[:usable]):
            value = sum(frame) * scale
            mono.append(value)
            sum_sq += value * value
        self.rms = math.sqrt(sum_sq / len(mono))
        self.dbfs = 20.0 * math.log10(max(self.rms, 1e-6))
        gain = self.gain
        resampled = self._resampler.feed(
            [max(-1.0, min(1.0, value * gain)) for value in mono]
        )
        if not resampled:
            return b""
        pcm = struct.pack(
            "<" + "h" * len(resampled),
            *(
                max(-32768, min(32767, int(round(sample * 32767.0))))
                for sample in resampled
            ),
        )
        return pcm


class MicBase:
    """Shared frame queue, mute handling and level metering for microphones."""

    kind = "base"

    def __init__(self, gain_db: float = 0.0) -> None:
        self._gain_db = resolve_gain_db(gain_db)
        self.muted = False
        self._lock = threading.Lock()
        self._frames: deque[bytes] = deque(maxlen=8)  # newest 320 ms
        self._pending = bytearray()
        self._active = False
        self._error: str | None = None
        self._ever_started = False
        self._dbfs = -90.0
        self._level = 0.0
        self._display_db = -90.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._life_lock = threading.Lock()

    # -- configuration / state ------------------------------------------------
    @property
    def gain_db(self) -> float:
        return self._gain_db

    def set_gain_db(self, value: float) -> None:
        self._gain_db = resolve_gain_db(value)

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    @property
    def available(self) -> bool:
        return True

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._wake = asyncio.Event()

    def meter(self) -> dict:
        with self._lock:
            muted = bool(self.muted)
            return {
                "level": 0.0 if muted else round(self._level, 4),
                "dbfs": -90.0 if muted else round(self._dbfs, 1),
                "active": self._active,
                "muted": muted,
                "error": self._error,
            }

    def _reset_buffers(self) -> None:
        with self._lock:
            self._frames.clear()
            self._pending.clear()
            self._dbfs = -90.0
            self._level = 0.0
            self._display_db = -90.0

    def _notify_wake(self) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                pass

    def _emit_pcm24(self, pcm: bytes, dbfs: float) -> None:
        """Called from a worker thread with freshly produced 24 kHz PCM16."""
        if not pcm:
            return
        added = False
        with self._lock:
            muted = bool(self.muted)
            if muted:
                pcm = b"\x00" * len(pcm)
                self._dbfs = -90.0
                self._display_db = -90.0
                self._level = 0.0
            else:
                display = max(dbfs, self._display_db - 1.5)
                self._display_db = display
                self._dbfs = dbfs
                self._level = level_from_dbfs(display)
            self._pending.extend(pcm)
            while len(self._pending) >= FRAME_BYTES:
                frame = bytes(self._pending[:FRAME_BYTES])
                del self._pending[:FRAME_BYTES]
                self._frames.append(frame)
                added = True
        if added:
            self._notify_wake()

    async def frames(self):
        """Yield 40 ms PCM16LE 24 kHz frames at capture pace."""
        while True:
            with self._lock:
                pcm = self._frames.popleft() if self._frames else None
            if pcm is not None:
                yield pcm
                continue
            with self._lock:
                active = self._active
                error = self._error
            if not active:
                if not self._ever_started:
                    raise MicError("Microphone is not running.")
                raise MicError(error or "Microphone stopped unexpectedly.")
            wake = self._wake
            if wake is None:
                raise MicError("Microphone loop is not bound.")
            wake.clear()
            with self._lock:
                if self._frames:
                    continue
                if not self._active:
                    continue
            await wake.wait()

    def start(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError

    def stop(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


class AlsaMic(MicBase):
    """Capture from the Car Thing PDM array through ``arecord``."""

    kind = "alsa"

    def __init__(
        self,
        device: str = "hw:0,0",
        channels: int = 4,
        rate: int = MIC_RATE,
        gain_db: float = 0.0,
        arecord: str = "arecord",
    ) -> None:
        super().__init__(gain_db=gain_db)
        self.device = device
        self.channels = channels
        self.rate = rate
        self._arecord = arecord
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._errfile = None
        self._stopping = True
        self._first_audio: threading.Event | None = None
        self._pipeline: MicPipeline | None = None

    @property
    def available(self) -> bool:
        return shutil.which(self._arecord) is not None

    def _command(self) -> list[str]:
        return [
            self._arecord,
            *DEFAULT_MIC_ARGS,
            "-D",
            self.device,
            "-c",
            str(self.channels),
            "-r",
            str(self.rate),
        ]

    def start(self) -> None:
        with self._life_lock:
            if self._active:
                return
            with self._lock:
                self._error = None
            self._reset_buffers()
            if shutil.which(self._arecord) is None:
                message = "arecord was not found (alsa-utils is missing)."
                with self._lock:
                    self._error = message
                raise MicError(message)
            try:
                self._pipeline = MicPipeline(
                    channels=self.channels,
                    gain_db=self._gain_db,
                )
            except Exception as exc:
                message = f"Microphone setup failed: {exc}"
                with self._lock:
                    self._error = message
                raise MicError(message) from exc
            errfile = tempfile.TemporaryFile()
            try:
                proc = subprocess.Popen(
                    self._command(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=errfile,
                    bufsize=0,
                    close_fds=True,
                )
            except OSError as exc:
                errfile.close()
                message = f"Microphone could not start: {exc}"
                with self._lock:
                    self._error = message
                raise MicError(message) from exc
            first = threading.Event()
            self._proc = proc
            self._errfile = errfile
            self._first_audio = first
            self._stopping = False
            with self._lock:
                self._active = True
                self._ever_started = True
            thread = threading.Thread(
                target=self._read_loop,
                args=(proc, errfile, first),
                name="musething-mic",
                daemon=True,
            )
            self._thread = thread
            thread.start()
        # Wait outside the lifecycle lock so stop() can still interrupt us.
        if not first.wait(2.5):
            self.stop()
            raise MicError(
                f"Microphone {self.device} did not deliver audio. "
                "Check that no other process is using the array."
            )
        if not self._stopping:
            with self._lock:
                error = self._error
            if error:
                self.stop()
                raise MicError(error)

    def _read_loop(self, proc, errfile, first: threading.Event) -> None:
        problem: str | None = None
        try:
            fd = proc.stdout.fileno()
            while not self._stopping:
                try:
                    raw = os.read(fd, 4096)
                except OSError as exc:
                    if not self._stopping:
                        problem = f"Microphone read failed: {exc}"
                    break
                if not raw:
                    break
                if self._pipeline is None:
                    break
                try:
                    pcm = self._pipeline.process(raw)
                    dbfs = self._pipeline.dbfs
                except Exception as exc:  # never kill the thread silently
                    problem = f"Microphone audio could not be processed: {exc}"
                    break
                self._emit_pcm24(pcm, dbfs)
                first.set()
        except Exception as exc:
            if not self._stopping:
                problem = f"Microphone capture failed: {exc}"
        finally:
            if not self._stopping:
                rc = proc.poll()
                if rc is None:
                    try:
                        rc = proc.wait(timeout=0.3)
                    except Exception:
                        rc = None
                detail = ""
                try:
                    errfile.seek(0)
                    lines = [
                        line.strip()
                        for line in errfile.read(4096).decode("utf-8", "replace").splitlines()
                        if line.strip()
                    ]
                    if lines:
                        detail = lines[-1][:160]
                except Exception:
                    pass
                message = problem or (
                    f"Microphone stopped: {detail}" if detail else
                    f"Microphone stopped (arecord exited with code {rc})."
                )
                with self._lock:
                    self._active = False
                    if self._error is None:
                        self._error = message
                    self._dbfs = -90.0
                    self._level = 0.0
                self._notify_wake()
            # Wake start() only after _error and _active are final.
            first.set()

    def stop(self) -> None:
        with self._life_lock:
            self._stopping = True
            proc = self._proc
            thread = self._thread
            errfile = self._errfile
            self._proc = None
            self._thread = None
            self._errfile = None
            with self._lock:
                self._active = False
                self._frames.clear()
                self._pending.clear()
                self._dbfs = -90.0
                self._level = 0.0
                self._display_db = -90.0
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            self._notify_wake()
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1.5)
            if proc is not None:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
                try:
                    if proc.stdout is not None:
                        proc.stdout.close()
                except Exception:
                    pass
            if errfile is not None:
                try:
                    errfile.close()
                except Exception:
                    pass
            self._pipeline = None
            self._first_audio = None


class SimMic(MicBase):
    """Synthetic microphone for the host demo; produces speech-like bursts."""

    kind = "sim"

    def __init__(self) -> None:
        super().__init__(gain_db=0.0)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._life_lock:
            if self._active:
                return
            self._reset_buffers()
            with self._lock:
                self._error = None
                self._active = True
                self._ever_started = True
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._run, name="musething-sim-mic", daemon=True
            )
            self._thread = thread
            thread.start()

    def _run(self) -> None:
        started = time.monotonic()
        n = 0
        while not self._stop_event.is_set():
            t = time.monotonic() - started
            cycle = t % 3.4
            talking = cycle < 2.0
            samples: list[int] = []
            gain = 0.0
            if talking:
                envelope = math.sin(math.pi * cycle / 2.0) ** 0.7
                gain = 0.22 * envelope
            for k in range(FRAME_SAMPLES):
                if gain <= 0.0:
                    samples.append(0)
                    continue
                ts = t + k / VOICE_RATE
                value = (
                    math.sin(2.0 * math.pi * 196.0 * ts)
                    + 0.45 * math.sin(2.0 * math.pi * 392.0 * ts)
                    + 0.2 * math.sin(2.0 * math.pi * (900.0 + 60.0 * math.sin(n * 0.05)) * ts)
                )
                samples.append(int(max(-1.0, min(1.0, value * gain / 1.65)) * 32767.0))
            pcm = struct.pack("<" + "h" * FRAME_SAMPLES, *samples)
            dbfs = 20.0 * math.log10(gain) if gain > 0.0 else -90.0
            self._emit_pcm24(pcm, dbfs)
            n += 1
            self._stop_event.wait(FRAME_SECONDS)

    def stop(self) -> None:
        with self._life_lock:
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            with self._lock:
                self._active = False
                self._frames.clear()
                self._pending.clear()
                self._dbfs = -90.0
                self._level = 0.0
                self._display_db = -90.0
            self._notify_wake()
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1.5)


FRAME_SECONDS = FRAME_SAMPLES / VOICE_RATE


# ---------------------------------------------------------------------------
# Playback outputs
# ---------------------------------------------------------------------------


def generate_test_tone(seconds: float = 1.0, volume: int = 70) -> bytes:
    """Return a pleasant 24 kHz mono PCM16 chime scaled to ``volume`` percent."""
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        seconds = 1.0
    seconds = max(0.04, min(seconds, 2.0))
    try:
        volume = int(volume)
    except (TypeError, ValueError):
        volume = 70
    volume = max(0, min(100, volume))
    samples = int(VOICE_RATE * seconds)
    amplitude = 32767.0 * (volume / 100.0) * 0.32
    half = samples / 2.0
    fade = max(1, int(VOICE_RATE * 0.012))
    out = bytearray(samples * 2)
    for index in range(samples):
        freq = 523.25 if index < half else 659.25
        envelope = 1.0
        if index < fade:
            envelope = index / fade
        elif index >= samples - fade:
            envelope = (samples - 1 - index) / fade
        value = int(amplitude * envelope * math.sin(2.0 * math.pi * freq * index / VOICE_RATE))
        struct.pack_into("<h", out, index * 2, max(-32768, min(32767, value)))
    return bytes(out)


def output_volume_class(choice: dict) -> str | None:
    """Return the saved-volume class for an active route, or None."""
    kind = choice.get("kind")
    if kind == "bluetooth" and choice.get("connected") is not False:
        return "bluetooth"
    if kind == "device" and choice.get("connected", True) is not False:
        return "device"
    return None


class NullOutput:
    """Discard reply audio: Muse replies appear on screen only."""

    queue_bytes = 7 * FRAME_BYTES
    output_latency = 0.0
    input_latency = 0.0

    def start(self) -> None:
        pass

    @property
    def queued_bytes(self) -> int:
        return 0

    def write(self, pcm: bytes) -> int:
        if not pcm or len(pcm) > FRAME_BYTES or len(pcm) % 2:
            raise ValueError("playback needs 1-960 PCM16 samples")
        return 0

    def flush(self) -> int:
        return 0

    def close(self) -> None:
        pass


class AplayOutput:
    """Play 24 kHz mono PCM16 through ALSA ``aplay`` with a small pipe.

    A writer thread feeds ``aplay`` from a bounded queue.  ``queued_bytes``
    counts PCM not yet accepted by the pipe, which lets VoiceCall pace itself.
    ``flush()`` cuts off audio already buffered in the pipe and ``aplay`` by
    terminating that child; the next write starts a new one.
    """

    queue_bytes = 7 * FRAME_BYTES
    output_latency = 0.45
    input_latency = 0.45  # conservative PDM capture latency for half-duplex gating

    def __init__(self, device: str, aplay: str = "aplay") -> None:
        self.device = device
        self._aplay = aplay
        self._cond = threading.Condition()
        self._queue: deque[bytes] = deque()
        self._queued = 0
        self._closed = False
        self._failed: str | None = None
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._started = False

    def _command(self) -> list[str]:
        return [
            self._aplay,
            "-q",
            "-D",
            self.device,
            "-t",
            "raw",
            "-f",
            "S16_LE",
            "-c",
            "1",
            "-r",
            str(VOICE_RATE),
            "--buffer-time=160000",
            "--period-time=40000",
        ]

    def start(self) -> None:
        with self._cond:
            if self._started or self._closed:
                return
            self._started = True
            thread = threading.Thread(
                target=self._run, name="musething-aplay", daemon=True
            )
            self._thread = thread
        thread.start()

    @property
    def queued_bytes(self) -> int:
        with self._cond:
            if self._closed:
                raise OSError("audio output closed")
            if self._failed:
                raise OSError(self._failed)
            return self._queued

    def write(self, pcm: bytes) -> int:
        if not pcm or len(pcm) > FRAME_BYTES or len(pcm) % 2:
            raise ValueError("playback needs 1-960 PCM16 samples")
        with self._cond:
            if self._closed:
                raise OSError("audio output closed")
            if self._failed:
                raise OSError(self._failed)
            if self._queued + len(pcm) > self.queue_bytes:
                raise OSError("audio output playback queue full")
            self._queue.append(pcm)
            self._queued += len(pcm)
            self._cond.notify_all()
            return self._queued

    def flush(self) -> int:
        with self._cond:
            discarded = self._queued
            self._queue.clear()
            self._queued = 0
            proc = self._proc
            self._proc = None
            self._cond.notify_all()
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        return discarded

    def close(self) -> None:
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self._queue.clear()
            self._queued = 0
            proc = self._proc
            self._proc = None
            thread = self._thread
            self._cond.notify_all()
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def _spawn(self):
        read_fd, write_fd = os.pipe()
        try:
            try:
                fcntl.fcntl(write_fd, fcntl.F_SETPIPE_SZ, 8192)
            except (OSError, AttributeError):
                pass
            errfile = tempfile.TemporaryFile()
            try:
                proc = subprocess.Popen(
                    self._command(),
                    stdin=read_fd,
                    stdout=subprocess.DEVNULL,
                    stderr=errfile,
                    bufsize=0,
                    close_fds=True,
                )
            except BaseException:
                errfile.close()
                raise
        except BaseException:
            os.close(read_fd)
            os.close(write_fd)
            raise
        os.close(read_fd)
        return proc, write_fd, errfile

    @staticmethod
    def _error_text(errfile) -> str:
        try:
            errfile.seek(0)
            lines = [
                line.strip()
                for line in errfile.read(4096).decode("utf-8", "replace").splitlines()
                if line.strip()
            ]
            if lines:
                return lines[-1][:160]
        except Exception:
            pass
        return ""

    def _fail(self, message: str) -> None:
        with self._cond:
            if self._failed is None:
                self._failed = message
            self._queue.clear()
            self._queued = 0
            self._cond.notify_all()

    def _run(self) -> None:
        proc = None
        fd = None
        errfile = None

        def close_child() -> None:
            nonlocal proc, fd, errfile
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
            if proc is not None:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
                proc = None
            if errfile is not None:
                try:
                    errfile.close()
                except Exception:
                    pass
                errfile = None

        try:
            while True:
                with self._cond:
                    while (
                        not self._closed
                        and self._failed is None
                        and not self._queue
                    ):
                        self._cond.wait(timeout=0.5)
                    if self._closed or self._failed is not None:
                        break
                    pcm = self._queue[0]

                if proc is None or proc.poll() is not None:
                    if proc is not None:
                        close_child()
                    if shutil.which(self._aplay) is None:
                        self._fail("aplay was not found (alsa-utils is missing).")
                        break
                    try:
                        proc, fd, errfile = self._spawn()
                    except Exception as exc:
                        self._fail(f"Audio output could not start: {exc}")
                        break
                    with self._cond:
                        if self._closed:
                            break
                        self._proc = proc

                broken: OSError | None = None
                try:
                    view = memoryview(pcm)
                    while view:
                        written = os.write(fd, view)
                        view = view[written:]
                except OSError as exc:
                    broken = exc

                if broken is not None:
                    with self._cond:
                        expected = self._proc is None or self._closed
                        self._proc = None
                    if not expected:
                        detail = self._error_text(errfile)
                        message = (
                            f"Audio output stopped: {detail}"
                            if detail
                            else "Audio output stopped unexpectedly."
                        )
                        self._fail(message)
                        close_child()
                        break
                    close_child()
                    continue

                with self._cond:
                    if self._queue and self._queue[0] is pcm:
                        self._queue.popleft()
                        self._queued -= len(pcm)
                        self._cond.notify_all()
        finally:
            with self._cond:
                self._proc = None
            close_child()


class ResilientOutput:
    """Wrap an output so a dead speaker degrades to text-only, not a dropped call."""

    def __init__(self, inner, on_fail=None) -> None:
        self.inner = inner
        self.on_fail = on_fail
        self.failed = False
        self.error: str | None = None
        self.queue_bytes = inner.queue_bytes

    def _mark_failed(self, exc: Exception) -> None:
        if self.failed:
            return
        self.failed = True
        self.error = str(exc) or "Audio output failed."
        if self.on_fail is not None:
            try:
                self.on_fail(self.error)
            except Exception:
                log.exception("output failure callback raised")

    @property
    def output_latency(self) -> float:
        return 0.0 if self.failed else float(getattr(self.inner, "output_latency", 0.0))

    @property
    def input_latency(self) -> float:
        return 0.0 if self.failed else float(getattr(self.inner, "input_latency", 0.0))

    def start(self) -> None:
        try:
            self.inner.start()
        except Exception as exc:
            self._mark_failed(exc)

    @property
    def queued_bytes(self) -> int:
        if self.failed:
            return 0
        try:
            return int(self.inner.queued_bytes)
        except Exception as exc:
            self._mark_failed(exc)
            return 0

    def write(self, pcm: bytes) -> int:
        if self.failed:
            return 0
        try:
            return self.inner.write(pcm)
        except ValueError:
            raise
        except Exception as exc:
            self._mark_failed(exc)
            return 0

    def flush(self) -> int:
        if self.failed:
            return 0
        try:
            return self.inner.flush()
        except Exception:
            return 0

    def close(self) -> None:
        try:
            self.inner.close()
        except Exception:
            log.exception("could not close audio output")


# ---------------------------------------------------------------------------
# ALSA playback device discovery
# ---------------------------------------------------------------------------

_PCM_LINE = re.compile(r"^(\d+)-(\d+):\s*(.*)$")
_CARD_LINE = re.compile(r"^\s*(\d+)\s+\[([^\]]+)\]:\s*(.*)$")


def parse_asound_cards(text: str) -> dict[int, str]:
    cards: dict[int, str] = {}
    for line in text.splitlines():
        match = _CARD_LINE.match(line)
        if not match:
            continue
        number = int(match.group(1))
        bracket = match.group(2).strip()
        rest = match.group(3).strip()
        name = bracket
        if " - " in rest:
            candidate = rest.split(" - ", 1)[1].strip()
            # The bracket holds the short ALSA ID (often "Device" or "Device_1");
            # the text after the dash is the human-readable card name.
            if candidate:
                name = candidate
        cards[number] = name or bracket or f"Card {number}"
    return cards


def parse_asound_pcm(text: str, cards_text: str = "") -> list[dict]:
    """Return playback devices from /proc/asound/pcm, e.g. plughw:1,0."""
    cards = parse_asound_cards(cards_text)
    devices: list[dict] = []
    seen: set[str] = set()
    for line in text.splitlines():
        match = _PCM_LINE.match(line.strip())
        if not match:
            continue
        card, device, rest = int(match.group(1)), int(match.group(2)), match.group(3)
        parts = [part.strip() for part in rest.split(":")]
        if not any(part.startswith("playback") for part in parts):
            continue
        ident = f"plughw:{card},{device}"
        if ident in seen:
            continue
        seen.add(ident)
        card_name = cards.get(card) or (parts[0] if parts else f"Card {card}")
        devices.append({
            "id": ident,
            "kind": "device",
            "card": card,
            "device": device,
            "label": f"{card_name} ({ident})",
        })
    devices.sort(key=lambda item: (item["card"], item["device"]))
    return devices


def list_playback_devices() -> list[dict]:
    proc = Path("/proc/asound")
    try:
        pcm = (proc / "pcm").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    try:
        cards_text = (proc / "cards").read_text(encoding="utf-8", errors="replace")
    except OSError:
        cards_text = ""
    return parse_asound_pcm(pcm, cards_text)


def resolve_output(selected: str, devices: list[dict]) -> dict:
    """Resolve the saved output setting to Bluetooth, USB, none, or auto.

    Auto prefers a connected Bluetooth speaker, then a USB DAC (any playback
    card other than card 0), then any playback card, then captions only.
    """
    by_id = {device["id"]: device for device in devices}
    if selected == "none":
        return {"kind": "none", "id": None, "label": "Text only"}
    if selected == "auto":
        bluetooth = next(
            (
                d for d in devices
                if d.get("kind") == "bluetooth" and d.get("connected")
            ),
            None,
        )
        if bluetooth is not None:
            return {
                "kind": "bluetooth",
                "id": bluetooth["id"],
                "mac": bluetooth.get("mac") or mac_from_output_id(bluetooth["id"]),
                "label": bluetooth["label"],
                "connected": True,
                "paired": bool(bluetooth.get("paired", True)),
                "auto": True,
            }
        usb = [d for d in devices if d.get("kind") != "bluetooth"]
        chosen = next((d for d in usb if d.get("card") != 0), None)
        if chosen is None:
            chosen = usb[0] if usb else None
        if chosen is None:
            return {"kind": "none", "id": None, "label": "Text only"}
        return {
            "kind": "device",
            "id": chosen["id"],
            "label": chosen["label"],
            "auto": True,
        }
    if is_bluetooth_output(selected):
        mac = mac_from_output_id(selected)
        device = by_id.get(selected)
        if device is not None:
            return {
                "kind": "bluetooth",
                "id": selected,
                "mac": device.get("mac") or mac,
                "label": device["label"],
                "connected": bool(device.get("connected")),
                "paired": bool(device.get("paired", True)),
            }
        return {
            "kind": "bluetooth",
            "id": selected,
            "mac": mac,
            "label": f"Bluetooth speaker ({selected[3:]}) (not connected)",
            "connected": False,
            "paired": False,
        }
    device = by_id.get(selected)
    if device is not None:
        return {
            "kind": "device",
            "id": selected,
            "label": device["label"],
            "connected": True,
        }
    return {
        "kind": "device",
        "id": selected,
        "label": f"{selected} (not detected)",
        "connected": False,
    }


def make_output(choice: dict, on_fail=None):
    """Build the layered output object for a resolved choice.

    A Bluetooth choice that is not connected returns a NullOutput, so captions
    stay immediate instead of waiting for ``aplay`` to fail.  If a connected
    speaker drops mid-reply, ResilientOutput catches the failure and the call
    continues with captions.
    """
    kind = choice.get("kind")
    if kind == "bluetooth" and choice.get("mac"):
        if choice.get("connected") is False:
            inner = NullOutput()
        else:
            inner = AplayOutput(bluealsa_device(choice["mac"]))
    elif kind == "device" and choice.get("id"):
        if choice.get("connected") is False:
            inner = NullOutput()
        else:
            inner = AplayOutput(str(choice["id"]))
    else:
        inner = NullOutput()
    return ResilientOutput(inner, on_fail=on_fail)
