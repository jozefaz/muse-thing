"""Persistent settings for the Muse Thing daemon."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .bluetooth_audio import (
    bluetooth_output_id,
    is_bluetooth_output,
    mac_from_output_id,
    normalize_mac,
)
from .wakeword import WAKE_SENSITIVITIES

log = logging.getLogger("musething.settings")

TABS = ("home", "chat", "face", "settings")
ONBOARDING_STEPS = ("welcome", "network", "token", "pairing", "speaker", "tour")

MIC_GAIN_CHOICES = (0.0, 6.0, 12.0, 18.0)
MIC_THRESHOLD_CHOICES = (0, 300, 800)
IDLE_TIMEOUT_CHOICES = (30, 60, 90, 180, 300)
VOLUME_CHOICES = tuple(range(0, 101, 10))

CHOICES = {
    "mic_gain_db": list(MIC_GAIN_CHOICES),
    "mic_threshold": list(MIC_THRESHOLD_CHOICES),
    "idle_timeout_s": list(IDLE_TIMEOUT_CHOICES),
    "wake_sensitivity": list(WAKE_SENSITIVITIES),
    "output_volume": list(VOLUME_CHOICES),
}

_OUTPUT_RE = re.compile(r"^plughw:\d+,\d+$")


class SettingsError(ValueError):
    """A settings change that the daemon refuses."""


@dataclass
class Settings:
    mic_device: str = "hw:0,0"
    mic_channels: int = 4
    mic_rate: int = 16000
    mic_gain_db: float = 0.0
    mic_threshold: int = 0  # 0 = open gate, higher = drops quieter frames
    idle_timeout_s: int = 90
    overall_timeout_s: int = 3600
    wake_word_enabled: bool = False
    wake_sensitivity: str = "default"
    output_device: str = "auto"  # "auto", "none", "plughw:CARD,DEV", or "bt:MAC"
    volume_bluetooth: int = 70  # 0-100 in steps of 10, saved for Bluetooth speakers
    volume_device: int = 70  # 0-100 in steps of 10, saved for USB/ALSA devices
    bluetooth_aliases: dict[str, str] = field(default_factory=dict)
    last_bluetooth_mac: str = ""
    mic_muted: bool = False
    onboarding_complete: bool = False
    onboarding_step: str = "welcome"
    onboarding_skipped: list[str] = field(default_factory=list)

    def apply_dict(self, data: object) -> None:
        """Load known values from saved JSON, keeping defaults for the rest."""
        if not isinstance(data, dict):
            return
        for key, value in data.items():
            if key not in self.__dataclass_fields__:
                continue
            try:
                if key == "output_device" or key in CHOICES or key in ("volume_bluetooth", "volume_device"):
                    value = validate_setting(key, value)
                elif key == "bluetooth_aliases":
                    if not isinstance(value, dict):
                        raise SettingsError("bluetooth_aliases must be an object")
                    aliases: dict[str, str] = {}
                    for raw_mac, alias in value.items():
                        mac = normalize_mac(raw_mac)
                        if mac is None or not isinstance(alias, str):
                            raise SettingsError("bluetooth_aliases needs MAC keys and text names")
                        name = " ".join(alias.split())
                        if not 1 <= len(name) <= 40:
                            raise SettingsError("bluetooth alias must be 1 to 40 characters")
                        aliases[mac] = name
                    value = aliases
                elif key == "last_bluetooth_mac":
                    if not isinstance(value, str):
                        raise SettingsError("last_bluetooth_mac must be a string")
                    raw_last = value.strip()
                    if raw_last:
                        mac = normalize_mac(raw_last)
                        if mac is None:
                            raise SettingsError("last_bluetooth_mac must be a Bluetooth address")
                        value = mac
                    else:
                        value = ""
                elif key in ("mic_muted", "wake_word_enabled", "onboarding_complete"):
                    if not isinstance(value, bool):
                        raise SettingsError(f"{key} must be true or false")
                elif key == "onboarding_step":
                    if value not in ONBOARDING_STEPS:
                        raise SettingsError("onboarding_step is not a known step")
                elif key == "onboarding_skipped":
                    if not isinstance(value, list) or any(
                        not isinstance(item, str) or item not in ONBOARDING_STEPS or item == "welcome"
                        for item in value
                    ):
                        raise SettingsError("onboarding_skipped is not a valid step list")
                    value = list(dict.fromkeys(value))
                elif key in ("mic_channels", "mic_rate", "overall_timeout_s"):
                    if isinstance(value, bool) or not isinstance(value, int):
                        raise SettingsError(f"{key} must be an integer")
                    if value <= 0:
                        raise SettingsError(f"{key} must be positive")
                elif key == "mic_device":
                    if not isinstance(value, str) or not value.strip():
                        raise SettingsError("mic_device must be a non-empty string")
                setattr(self, key, value)
            except SettingsError as exc:
                log.warning("ignoring saved setting %s: %s", key, exc)

    def to_dict(self) -> dict:
        return asdict(self)


def validate_setting(key: str, value: object) -> object:
    """Validate and normalize one user-changeable setting."""
    if key == "mic_gain_db":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SettingsError("mic_gain_db must be a number")
        value = float(value)
        if value not in MIC_GAIN_CHOICES:
            raise SettingsError("mic_gain_db is not an allowed choice")
        return value
    if key == "mic_threshold":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingsError("mic_threshold must be an integer")
        if value not in MIC_THRESHOLD_CHOICES:
            raise SettingsError("mic_threshold is not an allowed choice")
        return value
    if key == "idle_timeout_s":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingsError("idle_timeout_s must be an integer")
        if value not in IDLE_TIMEOUT_CHOICES:
            raise SettingsError("idle_timeout_s is not an allowed choice")
        return value
    if key == "wake_word_enabled":
        if not isinstance(value, bool):
            raise SettingsError("wake_word_enabled must be true or false")
        return value
    if key == "wake_sensitivity":
        if not isinstance(value, str) or value not in WAKE_SENSITIVITIES:
            raise SettingsError("wake_sensitivity is not an allowed choice")
        return value
    if key == "output_device":
        if not isinstance(value, str):
            raise SettingsError("output_device must be a string")
        clean = value.strip()
        if clean in ("auto", "none") or _OUTPUT_RE.fullmatch(clean):
            return clean
        if is_bluetooth_output(clean):
            mac = mac_from_output_id(clean)
            if mac is not None:
                return bluetooth_output_id(mac)
        raise SettingsError(
            "output_device must be auto, none, plughw:CARD,DEV, or bt:ADDRESS"
        )
    if key in ("output_volume", "volume_bluetooth", "volume_device"):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingsError(f"{key} must be an integer from 0 to 100 in steps of 10")
        if value not in VOLUME_CHOICES:
            raise SettingsError(f"{key} must be 0 to 100 in steps of 10")
        return value
    raise SettingsError(f"setting {key!r} cannot be changed")


class SettingsStore:
    """Settings backed by a small JSON file written atomically with mode 0600."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.settings = Settings()
        self.load()

    def load(self) -> Settings:
        self.settings = Settings()
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self.settings
        except OSError as exc:
            log.warning("could not read settings: %s", exc)
            return self.settings
        try:
            self.settings.apply_dict(json.loads(raw))
        except ValueError:
            log.warning("settings file is not valid JSON; using defaults")
        return self.settings

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(prefix=".settings-", dir=str(self.path.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.settings.to_dict(), handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def update(self, key: str, value: object) -> object:
        clean = validate_setting(key, value)
        setattr(self.settings, key, clean)
        self.save()
        return clean
