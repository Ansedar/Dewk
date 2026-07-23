"""Named out-of-tolerance (OOT) filter profiles.

A profile bundles the temperature/humidity tolerance bands a technician cares
about (e.g. "Cleanroom", "Storage") so they can be applied with one click
instead of retyping min/max limits every time. Profiles are persisted as JSON
next to config.ini and are machine-local (git-ignored), because acceptable
ranges differ per lab.

Pure module: no Qt, no DB — so it is trivially testable and importable anywhere.
Limits are stored in the profile's own unit ("F"/"C"); the caller converts as
needed when comparing against stored (°C) readings, exactly as findEventsBtn
already does for hand-typed limits.
"""
import json
from dataclasses import dataclass, asdict
from pathlib import Path

PROFILES_FILE = "filter_profiles.json"


@dataclass
class FilterProfile:
    name: str
    temp_enabled: bool = False
    temp_min: float | None = None
    temp_max: float | None = None
    hum_enabled: bool = False
    hum_min: float | None = None
    hum_max: float | None = None
    unit: str = "F"  # unit temp_min/temp_max are expressed in ("F" or "C")

    def temp_limits(self):
        """(min, max) temperature limits if enabled and both set, else None."""
        if self.temp_enabled and self.temp_min is not None and self.temp_max is not None:
            return (self.temp_min, self.temp_max)
        return None

    def hum_limits(self):
        """(min, max) humidity limits if enabled and both set, else None."""
        if self.hum_enabled and self.hum_min is not None and self.hum_max is not None:
            return (self.hum_min, self.hum_max)
        return None

    def validate(self):
        """Raise ValueError if the profile is unusable.

        A profile must have a name, at least one enabled band, and every enabled
        band must have numeric min <= max.
        """
        if not self.name.strip():
            raise ValueError("Profile name cannot be empty.")
        if not self.temp_enabled and not self.hum_enabled:
            raise ValueError("Enable at least a temperature or humidity band.")
        for label, enabled, low, high in (
            ("Temperature", self.temp_enabled, self.temp_min, self.temp_max),
            ("Humidity", self.hum_enabled, self.hum_min, self.hum_max),
        ):
            if not enabled:
                continue
            if low is None or high is None:
                raise ValueError(f"{label} band needs both a min and a max.")
            if low > high:
                raise ValueError(f"{label} min must not be greater than max.")


def _coerce(value):
    """Parse a stored limit into float or None (blank/None -> None)."""
    if value is None or value == "":
        return None
    return float(value)


def from_dict(data):
    """Build a FilterProfile from a plain dict (tolerant of missing keys)."""
    return FilterProfile(
        name=str(data.get("name", "")).strip(),
        temp_enabled=bool(data.get("temp_enabled", False)),
        temp_min=_coerce(data.get("temp_min")),
        temp_max=_coerce(data.get("temp_max")),
        hum_enabled=bool(data.get("hum_enabled", False)),
        hum_min=_coerce(data.get("hum_min")),
        hum_max=_coerce(data.get("hum_max")),
        unit=str(data.get("unit", "F")).strip().upper() or "F",
    )


def load_profiles(path=PROFILES_FILE):
    """Load the list of FilterProfiles; return [] if the file is missing/blank.

    A malformed file raises ValueError so the caller can report it rather than
    silently losing the tech's saved profiles.
    """
    p = Path(path)
    if not p.is_file():
        return []
    text = p.read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Could not read {path}: {e}")
    if not isinstance(raw, list):
        raise ValueError(f"{path} is not a list of profiles.")
    return [from_dict(item) for item in raw]


def save_profiles(profiles, path=PROFILES_FILE):
    """Write the list of FilterProfiles to JSON (pretty-printed)."""
    data = [asdict(p) for p in profiles]
    Path(path).write_text(
        json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
    )
