"""Data coordinator for AirRadar."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import Any
from urllib.parse import quote

from aiohttp import ClientError, ClientSession
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    ADSB_PROVIDERS,
    ADSBDB_URL,
    CONF_ALTITUDE_M,
    CONF_DISTANCE_KM,
    CONF_NOTIFICATIONS,
    CONF_NOTIFY_SERVICE,
    CONF_PASSAGE_SOURCE,
    CONF_POLL_INTERVAL,
    DEFAULT_ALTITUDE_M,
    DEFAULT_DISTANCE_KM,
    DEFAULT_NOTIFICATIONS,
    DEFAULT_NOTIFY_SERVICE,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    HYSTERESIS_KM,
    MAX_POSITION_AGE,
    MAX_RADAR_AIRCRAFT,
    MIN_PASSAGE_GRACE,
    PASSAGE_CLOUD,
    PASSAGE_CYD,
    USER_AGENT,
)
from .cyd import parse_cyd_passage
from .history import PassageHistory

_LOGGER = logging.getLogger(__name__)


def _setting(entry: ConfigEntry, key: str, default: Any) -> Any:
    """Read an option, falling back to initial config-entry data."""
    return entry.options.get(key, entry.data.get(key, default))


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometres."""
    radius_km = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    a = min(1.0, max(0.0, a))
    return radius_km * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _altitude_m(aircraft: dict[str, Any]) -> float | None:
    """Return aircraft altitude in metres."""
    raw = aircraft.get("alt_baro")
    if raw == "ground":
        return None
    if raw in (None, ""):
        raw = aircraft.get("alt_geom")
    try:
        feet = float(raw)
    except (TypeError, ValueError):
        return None
    return feet * 0.3048 if math.isfinite(feet) else None


def _callsign(aircraft: dict[str, Any]) -> str:
    """Return a normalized callsign."""
    return str(aircraft.get("flight") or "").strip()


def _aircraft_id(aircraft: dict[str, Any]) -> str:
    """Return a stable identifier for the current aircraft."""
    return str(aircraft.get("hex") or _callsign(aircraft) or "").strip()


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _retry_after(value: str | None) -> float:
    if value is None:
        return 60
    try:
        delay = float(value)
        return max(1, delay) if math.isfinite(delay) else 60
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            return max(1, (retry_at - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return 60


class AirRadarCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll ADS-B data and detect aircraft passages."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize AirRadar."""
        self.entry = entry
        self.session: ClientSession = async_get_clientsession(hass)
        self._active_ids: dict[str, float] = {}
        self._provider_not_before: dict[str, float] = {}
        self._last_success: datetime | None = None
        self._initialized = False
        self._passage_listeners: set[Callable[[dict[str, Any]], None]] = set()
        self._enrichment_cache: dict[str, tuple[datetime, dict[str, str]]] = {}
        self._history = PassageHistory(hass, entry.entry_id)
        self._cyd_recent: dict[tuple[str, str], float] = {}
        self.last_passage: dict[str, Any] | None = None
        self.last_error: str | None = None
        self.current_provider: str | None = None

        super().__init__(
            hass,
            logger=_LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=int(
                    _setting(entry, CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
                )
            ),
        )

    async def _async_setup(self) -> None:
        """Restore historical data before the first coordinator refresh."""
        await self._history.async_load()
        self.last_passage = self._history.latest

    @property
    def distance_limit_km(self) -> float:
        """Configured alert distance."""
        return float(_setting(self.entry, CONF_DISTANCE_KM, DEFAULT_DISTANCE_KM))

    @property
    def altitude_limit_m(self) -> int:
        """Configured alert altitude."""
        return int(_setting(self.entry, CONF_ALTITUDE_M, DEFAULT_ALTITUDE_M))

    @property
    def notifications_enabled(self) -> bool:
        """Whether direct phone notifications are enabled."""
        return bool(_setting(self.entry, CONF_NOTIFICATIONS, DEFAULT_NOTIFICATIONS))

    @property
    def notify_service(self) -> str:
        """Configured Home Assistant notify action."""
        return str(
            _setting(self.entry, CONF_NOTIFY_SERVICE, DEFAULT_NOTIFY_SERVICE)
        ).strip()

    @callback
    def async_add_passage_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Subscribe to passage events."""
        self._passage_listeners.add(listener)

        @callback
        def _remove() -> None:
            self._passage_listeners.discard(listener)

        return _remove

    @callback
    def _emit_passage(self, passage: dict[str, Any]) -> None:
        """Emit a passage to event entities."""
        for listener in tuple(self._passage_listeners):
            listener(passage)

    @property
    def passage_source(self) -> str:
        """Select a single source for new passages."""
        return _setting(self.entry, CONF_PASSAGE_SOURCE, PASSAGE_CLOUD)

    async def _async_get_json(
        self, url: str, timeout: float = 5
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        """Read a bounded JSON response without losing error status or headers."""
        try:
            async with asyncio.timeout(timeout):
                async with self.session.get(
                    url,
                    headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                ) as response:
                    headers = {key.lower(): value for key, value in response.headers.items()}
                    if response.status != 200:
                        return response.status, {}, headers
                    limit = 1024 * 1024
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        if len(body) + len(chunk) > limit:
                            raise UpdateFailed("Réponse ADS-B trop volumineuse")
                        body.extend(chunk)
                    content = json.loads(body)
                    if not isinstance(content, dict):
                        raise UpdateFailed("Objet JSON attendu")
                    return response.status, content, headers
        except (ClientError, TimeoutError, ValueError) as err:
            raise UpdateFailed(type(err).__name__) from err

    async def _async_fetch_aircraft(self) -> list[dict[str, Any]]:
        """Try available providers, preferring the last healthy one."""
        latitude = float(self.hass.config.latitude)
        longitude = float(self.hass.config.longitude)
        radius_nm = (self.distance_limit_km + HYSTERESIS_KM + 2.0) / 1.852
        failures = []
        providers = sorted(ADSB_PROVIDERS, key=lambda provider: provider[0] != self.current_provider)

        for name, template, minimum_interval in providers:
            if monotonic() < self._provider_not_before.get(name, 0):
                continue
            url = template.format(lat=f"{latitude:.6f}", lon=f"{longitude:.6f}", radius_nm=f"{radius_nm:.1f}")
            self._provider_not_before[name] = monotonic() + minimum_interval
            try:
                status, content, headers = await self._async_get_json(url)
            except UpdateFailed as err:
                failures.append(f"{name} · {err}")
                self._delay_provider(name, 60)
                continue

            if status != 200:
                failures.append(f"{name} · HTTP {status}")
                delay = _retry_after(headers.get("retry-after")) if status in (429, 503) else 60
                if status in (401, 403):
                    delay = 3600
                self._delay_provider(name, delay)
                continue

            aircraft = content.get("ac")
            if not isinstance(aircraft, list):
                failures.append(f"{name} · liste ac absente ou invalide")
                self._delay_provider(name, 60)
                continue

            if self.current_provider and self.current_provider != name:
                _LOGGER.info("Source ADS-B basculée de %s vers %s", self.current_provider, name)
            self.current_provider = name
            return [item for item in aircraft if isinstance(item, dict)]

        raise UpdateFailed(" / ".join(failures) or self.last_error or "Sources ADS-B en attente")

    def _delay_provider(self, name: str, seconds: float) -> None:
        self._provider_not_before[name] = max(self._provider_not_before[name], monotonic() + seconds)

    async def _async_enrich_callsign(self, callsign: str) -> dict[str, str]:
        """Get airline and route from ADSBDB, with a six-hour cache."""
        callsign = callsign.strip().upper()
        if not callsign:
            return {}

        now = datetime.now(UTC)
        cached = self._enrichment_cache.get(callsign)
        if cached and now < cached[0]:
            return cached[1]

        url = ADSBDB_URL.format(callsign=quote(callsign, safe=""))

        try:
            status, content, _ = await self._async_get_json(url, timeout=2)
        except UpdateFailed:
            status, content = 0, {}

        result: dict[str, str] = {}
        if status == 200:
            response = content.get("response")
            route = response.get("flightroute") if isinstance(response, dict) else None
            if isinstance(route, dict):
                airline = route.get("airline") or {}
                origin = route.get("origin") or {}
                destination = route.get("destination") or {}

                if isinstance(airline, dict):
                    result["company"] = str(airline.get("name") or "").strip()

                if isinstance(origin, dict) and isinstance(destination, dict):
                    origin_code = str(
                        origin.get("iata_code") or origin.get("icao_code") or ""
                    ).strip()
                    destination_code = str(
                        destination.get("iata_code")
                        or destination.get("icao_code")
                        or ""
                    ).strip()
                    if origin_code and destination_code:
                        result["route"] = f"{origin_code} → {destination_code}"

        self._enrichment_cache.pop(callsign, None)
        if len(self._enrichment_cache) >= 128:
            self._enrichment_cache.pop(next(iter(self._enrichment_cache)))
        self._enrichment_cache[callsign] = (now + timedelta(minutes=360 if result else 5), result)
        return result

    def _normalize_aircraft(
        self, aircraft: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Normalize ADS-B aircraft data."""
        try:
            lat = float(aircraft.get("lat"))
            lon = float(aircraft.get("lon"))
        except (TypeError, ValueError):
            return None

        age = _finite_number(aircraft.get("seen_pos"))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        if aircraft.get("seen_pos") is not None and (age is None or not 0 <= age <= MAX_POSITION_AGE):
            return None

        altitude = _altitude_m(aircraft)
        aircraft_id = _aircraft_id(aircraft)
        if not aircraft_id:
            return None

        speed = _finite_number(aircraft.get("gs"))
        heading = _finite_number(aircraft.get("track"))

        distance = _distance_km(
            float(self.hass.config.latitude),
            float(self.hass.config.longitude),
            lat,
            lon,
        )

        return {
            "id": aircraft_id,
            "hex": str(aircraft.get("hex") or "").strip(),
            "callsign": _callsign(aircraft) or aircraft_id,
            "company": str(aircraft.get("ownOp") or "").strip(),
            "route": "",
            "registration": str(aircraft.get("r") or "").strip(),
            "type": str(aircraft.get("t") or "").strip(),
            "model": str(aircraft.get("desc") or "").strip(),
            "distance_km": round(distance, 2),
            "altitude_m": round(altitude) if altitude is not None else None,
            "speed_kmh": round(speed * 1.852) if speed is not None else None,
            "heading_deg": round(heading % 360) % 360 if heading is not None else None,
            "lat": lat,
            "lon": lon,
            "on_ground": aircraft.get("alt_baro") == "ground",
            "position_age_seconds": age,
        }

    async def _async_notify(self, passage: dict[str, Any]) -> None:
        """Send the direct Home Assistant phone notification."""
        if not self.notifications_enabled:
            return

        action = self.notify_service
        if not action:
            return

        if "." not in action:
            _LOGGER.warning("Action de notification invalide: %s", action)
            return

        domain, service = action.split(".", 1)
        if domain != "notify":
            _LOGGER.warning("L'action de notification doit commencer par notify.")
            return

        if not self.hass.services.has_service(domain, service):
            _LOGGER.warning("Action de notification introuvable: %s", action)
            return

        first_line = passage["callsign"]
        if passage.get("company"):
            first_line += f" — {passage['company']}"

        details: list[str] = []
        if passage.get("route"):
            details.append(passage["route"])
        details.append(f"{passage['distance_km']:.2f} km")
        if passage.get("altitude_m") is not None:
            details.append(f"{int(passage['altitude_m'])} m")
        details.append(f"{int(passage.get('speed_kmh') or 0)} km/h")

        message = f"{first_line}\n" + " · ".join(details)

        await self.hass.services.async_call(
            domain,
            service,
            {
                "title": "✈️ Avion proche de la maison",
                "message": message,
            },
            blocking=False,
        )

    async def _async_process_passage(self, plane: dict[str, Any]) -> None:
        """Enrich, store, emit and optionally notify one new passage."""
        passage = dict(plane)
        passage["detected_at"] = datetime.now(UTC).isoformat()
        passage["source"] = PASSAGE_CLOUD
        enrichment = await self._async_enrich_callsign(plane["callsign"])
        if enrichment.get("company"):
            passage["company"] = enrichment["company"]
        if enrichment.get("route"):
            passage["route"] = enrichment["route"]

        await self._async_record_passage(passage)

    async def _async_record_passage(self, passage: dict[str, Any]) -> None:
        await self._history.async_add(passage)
        self.last_passage = self._history.latest
        self._emit_passage(passage)
        try:
            await self._async_notify(passage)
        except HomeAssistantError as err:
            _LOGGER.warning("Notification AirRadar non envoyée (%s)", type(err).__name__)

    async def async_receive_cyd_passage(self, payload: str, retained: bool) -> None:
        """Publish one AirRadar passage from a new CYD MQTT message."""
        if self.passage_source != PASSAGE_CYD or (passage := parse_cyd_passage(payload, retained)) is None:
            return
        key = (passage["callsign"].upper(), passage["registration"].upper())
        now = monotonic()
        self._cyd_recent = {identity: until for identity, until in self._cyd_recent.items() if until > now}
        if key in self._cyd_recent:
            return
        self._cyd_recent[key] = now + 30
        passage["source"] = PASSAGE_CYD
        passage["detected_at"] = datetime.now(UTC).isoformat()
        await self._async_record_passage(passage)
        if self.data is not None:
            self.data = self._snapshot(self.data, self.data["live_available"])
            self.async_update_listeners()

    async def _async_update_data(self) -> dict[str, Any]:
        """Refresh the live snapshot and keep historical passages during an outage."""
        try:
            raw_aircraft = await self._async_fetch_aircraft()
        except UpdateFailed as err:
            self.last_error = str(err)
            live_available = self._last_success is not None and (
                datetime.now(UTC) - self._last_success
                < max(timedelta(seconds=MAX_POSITION_AGE), self.update_interval * 2)
            )
            live = dict(self.data or {}) if live_available else {}
            return self._snapshot(live, live_available)

        self._last_success = datetime.now(UTC)
        self.last_error = None
        planes_by_id: dict[str, dict[str, Any]] = {}
        for raw in raw_aircraft:
            if (plane := self._normalize_aircraft(raw)) is None:
                continue
            previous = planes_by_id.get(plane["id"])
            if previous is None or (plane["position_age_seconds"] or 0) < (previous["position_age_seconds"] or 0):
                planes_by_id[plane["id"]] = plane
        planes = sorted(planes_by_id.values(), key=lambda item: item["distance_km"])

        nearest = planes[0] if planes else None
        if nearest:
            nearest.update(await self._async_enrich_callsign(nearest["callsign"]))

        eligible, new_passages = self._observe_passages(planes)
        if self.passage_source == PASSAGE_CLOUD:
            await self._history.async_update_minima(planes, self._active_ids)
            self.last_passage = self._history.latest
        for plane in new_passages:
            await self._async_process_passage(plane)

        return self._snapshot({
            "nearest": nearest,
            "aircraft_count": len(planes),
            "aircraft": planes[:MAX_RADAR_AIRCRAFT],
            "alert_active": bool(eligible),
        }, True)

    def _observe_passages(
        self, planes: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Keep a passage active through brief missed samples."""
        now = monotonic()
        provider_interval = next(
            (interval for name, _, interval in ADSB_PROVIDERS if name == self.current_provider), 0
        )
        grace = max(MIN_PASSAGE_GRACE, self.update_interval.total_seconds() * 3, provider_interval * 3)
        distance_limit = self.distance_limit_km
        altitude_limit = self.altitude_limit_m
        eligible = []
        new = []
        self._active_ids = {
            plane_id: seen for plane_id, seen in self._active_ids.items() if now - seen < grace
        }
        for plane in planes:
            plane_id = plane["id"]
            distance = plane["distance_km"]
            altitude = plane["altitude_m"]
            if distance > distance_limit + HYSTERESIS_KM:
                self._active_ids.pop(plane_id, None)
                continue
            already_active = plane_id in self._active_ids
            if already_active:
                self._active_ids[plane_id] = now
            if not plane["on_ground"] and altitude is not None and altitude <= altitude_limit and distance <= distance_limit:
                eligible.append(plane)
                self._active_ids[plane_id] = now
                if not already_active and self._initialized and self.passage_source == PASSAGE_CLOUD:
                    new.append(plane)
        self._initialized = True
        return eligible, new

    def _snapshot(self, live: dict[str, Any], available: bool) -> dict[str, Any]:
        total_today, closest_today = self._history.today(
            self.hass.config.time_zone, datetime.now(UTC)
        )
        return {
            "nearest": None,
            "aircraft_count": None,
            "aircraft": [],
            "alert_active": None,
            **live,
            "live_available": available,
            "last_passage": self.last_passage,
            "recent_passages": self._history.recent(),
            "passages_today": total_today,
            "closest_today": closest_today,
            "center": [self.hass.config.latitude, self.hass.config.longitude],
            "distance_limit_km": self.distance_limit_km,
            "altitude_limit_m": self.altitude_limit_m,
            "adsb_provider": self.current_provider,
            "last_error": self.last_error,
            "last_success": self._last_success.isoformat() if self._last_success else None,
            "feed_status": "degraded" if available and self.last_error else "live" if available else "unavailable",
            "passage_source": self.passage_source,
        }
