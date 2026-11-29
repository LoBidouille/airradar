"""Bounded local passage history for AirRadar."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MAX_PASSAGES, PASSAGE_CLOUD


class PassageHistory:
    """Store passages and retain the nearest observation for each active cloud passage."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry_id}", private=True, atomic_writes=True
        )
        self._passages: list[dict[str, Any]] = []
        self._open: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if isinstance(stored, dict) and isinstance(passages := stored.get("passages"), list):
            self._passages = [
                item for item in passages
                if isinstance(item, dict)
                and isinstance(item.get("detected_at"), str)
                and isinstance(item.get("min_distance_km"), (int, float))
            ][:MAX_PASSAGES]

    async def async_remove(self) -> None:
        await self._store.async_remove()

    @property
    def latest(self) -> dict[str, Any] | None:
        return dict(self._passages[0]) if self._passages else None

    def recent(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._passages[:12]]

    def today(self, time_zone: str, now: datetime) -> tuple[int, dict[str, Any] | None]:
        zone = ZoneInfo(time_zone)
        today = now.astimezone(zone).date()
        candidates = []
        for passage in self._passages:
            stamp = dt_util.parse_datetime(passage.get("detected_at", ""))
            if stamp and stamp.astimezone(zone).date() == today:
                candidates.append(passage)
        nearest = min(candidates, key=lambda item: item["min_distance_km"], default=None)
        return len(candidates), dict(nearest) if nearest else None

    async def async_add(self, passage: dict[str, Any]) -> None:
        item = {**passage, "min_distance_km": passage["distance_km"]}
        self._passages.insert(0, item)
        del self._passages[MAX_PASSAGES:]
        if passage["source"] == PASSAGE_CLOUD:
            self._open[passage["id"]] = item
        await self._async_save()

    async def async_update_minima(self, planes: list[dict[str, Any]], active: dict[str, float]) -> None:
        self._open = {key: item for key, item in self._open.items() if key in active}
        changed = False
        for plane in planes:
            item = self._open.get(plane["id"])
            if item is not None and plane["distance_km"] < item["min_distance_km"]:
                item["min_distance_km"] = plane["distance_km"]
                changed = True
        if changed:
            await self._async_save()

    async def _async_save(self) -> None:
        await self._store.async_save({"passages": [dict(item) for item in self._passages]})
