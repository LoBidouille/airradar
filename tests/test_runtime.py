"""Exercise AirRadar's integration runtime with an isolated Home Assistant core."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from homeassistant import auth, bootstrap, loader
from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntries, ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.setup import async_setup_component

from custom_components.airradar.coordinator import AirRadarCoordinator
from custom_components.airradar.history import PassageHistory


def make_entry(options=None):
    return ConfigEntry(
        domain="airradar", title="AirRadar", data={}, options=options or {},
        source="user", version=1, minor_version=1, unique_id="test-airradar",
        entry_id=None, discovery_keys=MappingProxyType({}), subentries_data=None,
        pref_disable_new_entities=None, pref_disable_polling=None,
    )


class RuntimeTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        (root / "custom_components").symlink_to(Path(__file__).resolve().parents[1] / "custom_components")
        self.hass = HomeAssistant(str(root))
        self.hass.config.latitude = 43.2965
        self.hass.config.longitude = 5.3698
        self.hass.config.time_zone = "Europe/Paris"
        self.hass.config_entries = ConfigEntries(self.hass, {})
        loader.async_setup(self.hass)
        await loader.async_get_custom_components(self.hass)
        await bootstrap.async_load_base_functionality(self.hass)
        self.hass.auth = await auth.auth_manager_from_config(
            self.hass, [{"type": "homeassistant"}], []
        )
        client = patch("custom_components.airradar.coordinator.async_get_clientsession")
        client.start()
        self.addCleanup(client.stop)

    async def asyncTearDown(self):
        await self.hass.async_stop(force=True)

    async def test_loads_dashboard_resource_and_native_entities(self):
        entry = make_entry()
        with patch.object(AirRadarCoordinator, "_async_fetch_aircraft", new=AsyncMock(return_value=[])):
            self.assertTrue(await async_setup_component(self.hass, "airradar", {}))
            await self.hass.config_entries.async_add(entry)
            await self.hass.async_block_till_done()
            self.assertEqual(entry.state, ConfigEntryState.LOADED)
            radar = self.hass.states.get("sensor.airradar_radar")
            self.assertEqual(radar.state, "live")
            self.assertEqual(radar.attributes["aircraft"], [])
            self.assertIn(
                "/airradar/airradar-card.js",
                [resource.canonical for resource in self.hass.http.app.router.resources()],
            )
            self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))

    async def test_mqtt_passage_is_emitted_once_and_survives_reload(self):
        entry = make_entry({"passage_source": "cyd", "notifications": False})
        coordinator = AirRadarCoordinator(self.hass, entry)
        await coordinator._async_setup()
        observed = []
        coordinator.async_add_passage_listener(observed.append)
        payload = json.dumps({
            "event_type": "passage", "callsign": "SIM123", "registration": "F-TEST",
            "distance_km": 1.4, "altitude_m": 1700, "speed_kmh": 300, "heading_deg": 200,
        })
        await coordinator.async_receive_cyd_passage(payload, retained=True)
        await coordinator.async_receive_cyd_passage(payload, retained=False)
        await coordinator.async_receive_cyd_passage(payload, retained=False)
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0]["source"], "cyd")
        restored = PassageHistory(self.hass, entry.entry_id)
        await restored.async_load()
        self.assertEqual(restored.latest["min_distance_km"], 1.4)
        self.assertEqual(restored.latest["callsign"], "SIM123")

    async def test_configured_cyd_subscribes_and_unsubscribes(self):
        entry = make_entry({"passage_source": "cyd", "notifications": False})
        removed = Mock()

        @callback
        def unsubscribe():
            removed()

        with (
            patch.object(AirRadarCoordinator, "_async_fetch_aircraft", new=AsyncMock(return_value=[])),
            patch.object(mqtt, "async_wait_for_mqtt_client", new=AsyncMock(return_value=True)),
            patch.object(mqtt, "async_subscribe", new=AsyncMock(return_value=unsubscribe)) as subscribe,
        ):
            self.assertTrue(await async_setup_component(self.hass, "airradar", {}))
            await self.hass.config_entries.async_add(entry)
            self.assertEqual(entry.state, ConfigEntryState.LOADED)
            _hass, topic, receive = subscribe.await_args.args
            self.assertEqual(topic, "cyd_air_radar/event/pass")
            await receive(SimpleNamespace(payload=json.dumps({
                "event_type": "passage", "callsign": "CYD42", "distance_km": 1.2,
                "altitude_m": 1000, "speed_kmh": 200, "heading_deg": 90,
            }), retain=False))
            self.assertEqual(entry.runtime_data.last_passage["callsign"], "CYD42")
            self.assertTrue(await self.hass.config_entries.async_unload(entry.entry_id))
            removed.assert_called_once()
