"""Regression tests for AirRadar feed and passage handling."""

from datetime import timedelta
from time import monotonic
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock

from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.airradar.coordinator import AirRadarCoordinator


class CoordinatorHarness(AirRadarCoordinator):
    """Construct the coordinator without a Home Assistant event loop."""

    def __init__(self):
        self.hass = SimpleNamespace(config=SimpleNamespace(latitude=43.0, longitude=5.0, time_zone="UTC"))
        self.entry = SimpleNamespace(data={}, options={})
        self._provider_not_before = {}
        self._active_ids = {}
        self._initialized = False
        self._last_success = None
        self._last_api_warning = None
        self._enrichment_cache = {}
        self._history = SimpleNamespace(
            today=lambda *_: (0, None), recent=list, latest=None, async_update_minima=AsyncMock(),
        )
        self._cyd_recent = {}
        self.current_provider = None
        self.last_error = None
        self.last_passage = None
        self.data = None
        self.update_interval = timedelta(seconds=15)
        self._async_enrich_callsign = AsyncMock(return_value={})
        self._async_process_passage = AsyncMock()


AIRCRAFT = {
    "hex": "abcdef", "flight": "TEST42", "lat": 43.0, "lon": 5.01,
    "alt_baro": 4000, "gs": 100, "track": 90, "seen_pos": 2,
}


class ProviderTests(IsolatedAsyncioTestCase):
    async def test_retry_after_survives_backup_success(self):
        radar = CoordinatorHarness()
        radar._async_get_json = AsyncMock(side_effect=[
            (429, {}, {"retry-after": "3600"}),
            (200, {"ac": [AIRCRAFT]}, {}),
            (200, {"ac": []}, {}),
        ])
        self.assertEqual(await radar._async_fetch_aircraft(), [AIRCRAFT])
        self.assertGreater(radar._provider_not_before["ADSB.lol"] - monotonic(), 3500)
        radar._provider_not_before[radar.current_provider] = 0
        self.assertEqual(await radar._async_fetch_aircraft(), [])
        urls = [call.args[0] for call in radar._async_get_json.await_args_list]
        self.assertIn("api.adsb.lol", urls[0])
        self.assertEqual(urls[1], urls[2])

    async def test_missing_aircraft_array_tries_next_provider(self):
        radar = CoordinatorHarness()
        radar._async_get_json = AsyncMock(side_effect=[
            (200, {}, {}),
            (200, {"ac": [AIRCRAFT]}, {}),
        ])
        self.assertEqual(await radar._async_fetch_aircraft(), [AIRCRAFT])


class PassageTests(IsolatedAsyncioTestCase):
    async def test_one_missing_sample_does_not_rearm(self):
        radar = CoordinatorHarness()
        radar._async_fetch_aircraft = AsyncMock(side_effect=[[], [AIRCRAFT], [], [AIRCRAFT]])
        for _ in range(4):
            radar.data = await radar._async_update_data()
        self.assertEqual(radar._async_process_passage.await_count, 1)

    async def test_valid_exit_rearms(self):
        radar = CoordinatorHarness()
        outside = dict(AIRCRAFT, lon=5.045)
        radar._async_fetch_aircraft = AsyncMock(side_effect=[[], [AIRCRAFT], [outside], [AIRCRAFT]])
        for _ in range(4):
            radar.data = await radar._async_update_data()
        self.assertEqual(radar._async_process_passage.await_count, 2)

    async def test_outage_preserves_history_but_expires_live_data(self):
        radar = CoordinatorHarness()
        radar._async_fetch_aircraft = AsyncMock(return_value=[AIRCRAFT])
        radar.data = await radar._async_update_data()
        radar.last_passage = {"callsign": "TEST42"}
        radar._last_success -= timedelta(minutes=5)
        radar._async_fetch_aircraft = AsyncMock(side_effect=UpdateFailed("simulated"))
        snapshot = await radar._async_update_data()
        self.assertFalse(snapshot["live_available"])
        self.assertIsNone(snapshot["nearest"])
        self.assertEqual(snapshot["last_passage"]["callsign"], "TEST42")


class PositionTests(TestCase):
    def test_stale_and_invalid_positions_are_ignored(self):
        radar = CoordinatorHarness()
        for fields in ({"seen_pos": 120}, {"lat": "NaN"}, {"lon": 200}):
            self.assertIsNone(radar._normalize_aircraft(AIRCRAFT | fields))
        self.assertEqual(radar._normalize_aircraft(AIRCRAFT)["heading_deg"], 90)
