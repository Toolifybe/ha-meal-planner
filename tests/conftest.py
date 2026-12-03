"""Shared fixtures: a Home Assistant test instance with its own empty /config folder."""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.meal_planner.const import DAYS, DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"


if sys.platform == "win32":
    # On Windows the asyncio event loop needs a local socket pair, which the HA test
    # plugin blocks. Only there the block is switched off; CI (Linux) keeps it.
    import pytest_socket

    pytest_socket.disable_socket = lambda *args, **kwargs: None

    # aiodns (used by the HTTP test client) needs a SelectorEventLoop on Windows.
    import asyncio

    from homeassistant.runner import HassEventLoopPolicy

    HassEventLoopPolicy._loop_factory = asyncio.SelectorEventLoop

    # pycares starts one lasting helper thread the first time a DNS channel closes; start it
    # now so the cleanup check of the first test with an HTTP client does not count it.
    import gc

    import pycares

    pycares.Channel().close()
    gc.collect()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load integrations from custom_components."""


@pytest.fixture(autouse=True)
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """Data files go to a temporary folder, never to a real /config."""
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    config_entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, title="Meal Planner")
    config_entry.add_to_hass(hass)
    return config_entry


@pytest.fixture
async def loaded(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def week_key(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def write(config: Path, name: str, data) -> None:
    (config / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def today_plan(**day) -> dict:
    """Planning file (v2 format) with `day` as tonight."""
    today = dt_util.now().date()
    days = {d: {} for d in DAYS}
    days[DAYS[today.weekday()]] = day
    return {week_key(today): {"days": days}}


RECIPE = {"id": "r1", "name": "Stoofvlees met frietjes", "image": "https://example.com/s.jpg",
          "ingredients": [{"name": "rundvlees", "amount": 1, "unit": "kg"}], "steps": []}
