"""Optional local Hey Muse wake-word support.

The pinned Muse Gadget SDK supplies the native detector and the input wrapper
that keeps waiting audio local until a wake.  Construction is lazy so images
without ``libmuse_wakeword.so`` still run the normal dial and UI flow.
"""

from __future__ import annotations

import logging

log = logging.getLogger("musething.wakeword")

WAKE_WORD_LABEL = "Hey Muse"
WAKE_SENSITIVITIES = ("low", "default", "high")
# Seconds of post-preroll microphone audio a wake-started call waits for speech.
# The SDK ends the call with ``no_speech`` after this much silence.
WAKE_SPEECH_TIMEOUT_S = 5.0


class WakeWordSetupError(RuntimeError):
    """The wake-word detector or listener cannot start on this image."""

    def __init__(self, message: str, *, unavailable: bool = False) -> None:
        super().__init__(message)
        self.unavailable = bool(unavailable)


def create_detector(sensitivity: str = "default"):
    """Create the SDK's native Hey Muse detector."""
    try:
        from musegadget.wakeword import WakeWordDetector, WakeWordUnavailableError
    except Exception as exc:
        raise WakeWordSetupError(
            "Muse SDK wake-word support is not installed on this image.",
            unavailable=True,
        ) from exc
    try:
        return WakeWordDetector(sensitivity=sensitivity)
    except WakeWordUnavailableError as exc:
        raise WakeWordSetupError(
            "Hey Muse is unavailable: the native wake-word library "
            "(libmuse_wakeword.so) is not installed.",
            unavailable=True,
        ) from exc
    except ValueError as exc:
        raise WakeWordSetupError(f"Wake-word sensitivity is invalid: {exc}") from exc
    except Exception as exc:
        raise WakeWordSetupError(
            f"Wake word could not start ({type(exc).__name__})."
        ) from exc


def create_listener(source, detector, *, realtime: bool = True):
    """Wrap live 24 kHz microphone frames with local wake-word admission."""
    try:
        from musegadget.wakeword_input import WakeWordInput
    except Exception as exc:
        raise WakeWordSetupError(
            "Muse SDK wake-word input is not installed on this image.",
            unavailable=True,
        ) from exc
    try:
        return WakeWordInput(source, detector, realtime=realtime)
    except Exception as exc:
        raise WakeWordSetupError(
            f"Wake-word listener could not start ({type(exc).__name__})."
        ) from exc


def close_detector(detector) -> None:
    if detector is None:
        return
    try:
        detector.close()
    except Exception:
        log.warning("could not close wake-word detector", exc_info=True)


def wake_call_options(wake_input, speech_timeout: float = WAKE_SPEECH_TIMEOUT_S) -> dict:
    """VoiceCall arguments that stop a false wake after a quiet post-roll."""
    try:
        preroll = int(getattr(wake_input, "preroll_bytes", 0) or 0)
    except (TypeError, ValueError):
        preroll = 0
    return {
        "speech_timeout": float(speech_timeout),
        "speech_after_bytes": max(0, preroll),
    }
