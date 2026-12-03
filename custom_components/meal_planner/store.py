"""Data files of the Meal Planner: safe loading and saving, and the one-time backup."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from datetime import datetime

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import (
    BACKUP_DIR, DATA_FILES, DAYS, DOMAIN, EVENT, FIXED_PRODUCTS_FILE, PLANNING_FILE, RECIPES_FILE, SHOPPING_FILE,
)

_LOGGER = logging.getLogger(__name__)


class DataFileError(Exception):
    """A data file exists but cannot be read. Never overwrite it."""


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_json(path: str, default):
    """Load a data file.

    A missing file gives the default. A broken file is NOT treated as empty
    (that used to wipe all data on the next save): it is copied aside, the
    last good backup (.bak) is used, and if that fails too an error is raised
    so nothing gets overwritten.
    """
    if not os.path.exists(path):
        return default
    try:
        data = _read(path)
        if isinstance(data, type(default)):
            return data
        raise ValueError(f"unexpected type {type(data).__name__}")
    except (ValueError, OSError) as err:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            shutil.copy2(path, f"{path}.corrupt-{stamp}")
        except OSError:
            pass
        bak = path + ".bak"
        if os.path.exists(bak):
            try:
                data = _read(bak)
                if isinstance(data, type(default)):
                    _LOGGER.warning("Meal Planner: %s was damaged (%s), backup used", path, err)
                    return data
            except (ValueError, OSError):
                pass
        _LOGGER.error("Meal Planner: %s cannot be read (%s); nothing will be overwritten", path, err)
        raise DataFileError(f"{os.path.basename(path)} is damaged") from err


def save_json(path: str, data):
    """Write atomically: temp file first, keep the previous version as .bak."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(path):
        try:
            shutil.copy2(path, path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)


class Store:
    """Read-modify-write on the JSON files, one change at a time."""

    def __init__(self, hass: HomeAssistant):
        self.hass = hass
        self.lock = asyncio.Lock()
        self.recipes = hass.config.path(RECIPES_FILE)
        self.planning = hass.config.path(PLANNING_FILE)
        self.shopping = hass.config.path(SHOPPING_FILE)
        self.fixed = hass.config.path(FIXED_PRODUCTS_FILE)

    async def load(self, path, default):
        return await self.hass.async_add_executor_job(load_json, path, default)

    async def update(self, path, default, fn):
        """Load, let fn change the data in place, save. Returns fn's result."""
        async with self.lock:
            data = await self.load(path, default)
            result = fn(data)
            await self.hass.async_add_executor_job(save_json, path, data)
            return result

    def fire(self, what, week=None):
        self.hass.bus.async_fire(EVENT, {"what": what, "week": week})


def loaded_store(hass: HomeAssistant) -> Store | None:
    """The store of the loaded config entry, or None while the integration is not loaded."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    return None


def backup_once(hass: HomeAssistant) -> str | None:
    """Copy all data files to /config/meal_planner_backup_v2/ the first time v3 starts.

    An existing backup folder is never touched, so the copy always holds the data
    exactly as it was before the update. Returns the folder when a backup was made.
    """
    target = hass.config.path(BACKUP_DIR)
    if os.path.exists(target):
        return None
    files = [hass.config.path(name + ext) for name in DATA_FILES for ext in ("", ".bak")]
    files = [f for f in files if os.path.isfile(f)]
    if not files:
        return None
    tmp = target + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for f in files:
        shutil.copy2(f, os.path.join(tmp, os.path.basename(f)))
    os.replace(tmp, target)
    return target


def empty_week():
    return {"days": {day: {"breakfast": None, "lunch": None, "dinner": None, "servings": 4}
                     for day in DAYS}}


async def todays_dinner(store: Store) -> dict:
    now = dt_util.now()  # HA's time zone, not the server's
    iso = now.isocalendar()
    week = f"{iso[0]}-W{iso[1]:02d}"
    day = DAYS[now.weekday()]
    all_planning = await store.load(store.planning, {})
    recipes = await store.load(store.recipes, [])
    day_data = all_planning.get(week, empty_week()).get("days", {}).get(day, {}) or {}
    dinner_id = day_data.get("dinner")
    recipe = next((r for r in recipes if r.get("id") == dinner_id), None) if dinner_id else None
    return {
        "day": day,
        "date": now.date().isoformat(),
        "week": week,
        "recipe": recipe,
        "nocook": day_data.get("nocook") or None,
        "note": day_data.get("note") or "",
    }
