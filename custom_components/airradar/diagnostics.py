"""Diagnostics for AirRadar without positions or passage details."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict:
    """Expose feed health without home coordinates or configuration secrets."""
    coordinator = entry.runtime_data
    data = coordinator.data or {}
    return {key: data.get(key) for key in (
        "feed_status", "adsb_provider", "last_success", "last_error",
        "aircraft_count", "passage_source",
    )}
