"""Decode a passage message from the CYD Air Radar MQTT topic."""

from __future__ import annotations

import json
import math
from typing import Any


def valid_topic(topic: str) -> bool:
    """Require a concrete topic, with no MQTT wildcards."""
    return bool(topic and len(topic) <= 1024 and not any(ord(char) < 32 or char in "+#" for char in topic))


def parse_cyd_passage(payload: str, retained: bool) -> dict[str, Any] | None:
    """Accept fresh firmware passage messages with finite values."""
    if retained or not isinstance(payload, str) or len(payload) > 4096:
        return None
    try:
        data = json.loads(payload)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("event_type") != "passage":
        return None
    callsign = data.get("callsign")
    if not isinstance(callsign, str) or not callsign.strip():
        return None
    numbers = {}
    for key, limits in {
        "distance_km": (0, 300),
        "altitude_m": (-500, 60000),
        "speed_kmh": (0, 12000),
        "heading_deg": (0, 360),
    }.items():
        try:
            value = float(data[key])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(value) or not limits[0] <= value <= limits[1]:
            return None
        numbers[key] = value
    return {
        **numbers,
        "callsign": callsign.strip()[:24],
        **{key: str(data.get(key) or "").strip()[:96] for key in ("company", "route", "registration", "type")},
    }
