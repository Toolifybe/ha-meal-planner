"""Sensor "Dinner today": tonight's planned dinner, for automations and dashboards."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change

from . import MealPlannerConfigEntry
from .const import DOMAIN, EVENT
from .store import DataFileError, Store, todays_dinner

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0
MAX_STATE = 255


def _image_link(image: Any) -> str | None:
    """Only web links and local paths: uploaded photos (data:image, up to 400 kB)
    would bloat the state and the recorder database."""
    if isinstance(image, str) and image.startswith(("http://", "https://", "/")) and len(image) <= 2000:
        return image
    return None


async def async_setup_entry(
    hass: HomeAssistant, entry: MealPlannerConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([DinnerTodaySensor(entry.entry_id, entry.runtime_data)])


class DinnerTodaySensor(SensorEntity):
    """Recipe name, or the no-cook choice (e.g. Restaurant); unknown when nothing is planned."""

    _attr_has_entity_name = True
    _attr_translation_key = "dinner_today"
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"image", "note"})

    def __init__(self, entry_id: str, store: Store) -> None:
        self._store = store
        self._attr_unique_id = f"{entry_id}_dinner_today"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Meal Planner",
            entry_type=DeviceEntryType.SERVICE,
        )
        self._attrs: dict[str, Any] = {}
        self._broken = False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._attrs

    async def async_added_to_hass(self) -> None:
        # Planning changed (card, action) → update at once; and just after midnight for the new day.
        self.async_on_remove(self.hass.bus.async_listen(EVENT, self._changed))
        self.async_on_remove(async_track_time_change(self.hass, self._changed, hour=0, minute=0, second=5))
        await self._refresh()

    @callback
    def _changed(self, event: Event | Any = None) -> None:
        if isinstance(event, Event) and event.data.get("what") in ("shopping", "fixed"):
            return  # shopping lists do not change tonight's dinner
        self.hass.async_create_task(self._refresh(write=True))

    async def _refresh(self, write: bool = False) -> None:
        try:
            data = await todays_dinner(self._store)
        except DataFileError as err:
            if not self._broken:
                _LOGGER.warning("Meal Planner: dinner today not available: %s", err)
            self._broken = True
            self._attr_available = False
        else:
            if self._broken:
                _LOGGER.info("Meal Planner: dinner today available again")
            self._broken = False
            self._attr_available = True
            recipe = data.get("recipe") or {}
            value = recipe.get("name") or data.get("nocook") or None
            self._attr_native_value = value[:MAX_STATE] if value else None
            self._attrs = {
                "recipe_id": recipe.get("id"),
                "no_cook": bool(data.get("nocook")) and not recipe,
                "note": data.get("note") or "",
                "image": _image_link(recipe.get("image")),
                "date": data.get("date"),
                "week": data.get("week"),
            }
        if write:
            self.async_write_ha_state()
