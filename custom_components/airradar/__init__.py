"""AirRadar Home Assistant custom integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.typing import ConfigType

from .const import CONF_CYD_TOPIC, DEFAULT_CYD_TOPIC, PASSAGE_CYD
from .coordinator import AirRadarCoordinator, _setting
from .history import PassageHistory

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.EVENT,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the packaged dashboard module as a Home Assistant resource."""
    card = Path(__file__).parent / "www" / "airradar-card.js"
    await hass.http.async_register_static_paths([
        StaticPathConfig("/airradar/airradar-card.js", str(card), False),
    ])
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up AirRadar from a config entry."""
    coordinator = AirRadarCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if coordinator.passage_source == PASSAGE_CYD:
        try:
            await _async_subscribe_cyd(hass, entry, coordinator)
        except ConfigEntryNotReady:
            await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
            raise
    return True


async def _async_subscribe_cyd(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AirRadarCoordinator
) -> None:
    from homeassistant.components import mqtt

    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady("Le courtier MQTT du CYD est indisponible")

    async def receive(message: mqtt.ReceiveMessage) -> None:
        await coordinator.async_receive_cyd_passage(message.payload, message.retain)

    topic = _setting(entry, CONF_CYD_TOPIC, DEFAULT_CYD_TOPIC)
    entry.async_on_unload(await mqtt.async_subscribe(hass, topic, receive, qos=0))


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload AirRadar."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the local history when the user deletes the integration."""
    await PassageHistory(hass, entry.entry_id).async_remove()
