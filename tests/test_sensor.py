"""Sensor "Dinner today"."""
from datetime import timedelta
from pathlib import Path

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.meal_planner.const import DAYS, PLANNING_FILE, RECIPES_FILE

from .conftest import RECIPE, today_plan, week_key, write

ENTITY = "sensor.meal_planner_dinner_today"


async def _setup(hass: HomeAssistant, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_recipe_tonight(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write(config_dir, RECIPES_FILE, [RECIPE])
    write(config_dir, PLANNING_FILE, today_plan(dinner="r1", note="gasten"))
    await _setup(hass, entry)
    state = hass.states.get(ENTITY)
    assert state.state == "Stoofvlees met frietjes"
    assert state.attributes["recipe_id"] == "r1"
    assert state.attributes["no_cook"] is False
    assert state.attributes["note"] == "gasten"
    assert state.attributes["image"] == "https://example.com/s.jpg"
    assert er.async_get(hass).async_get(ENTITY).unique_id == f"{entry.entry_id}_dinner_today"


async def test_no_cook_and_nothing(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write(config_dir, PLANNING_FILE, today_plan(nocook="🍴 Restaurant"))
    await _setup(hass, entry)
    state = hass.states.get(ENTITY)
    assert state.state == "🍴 Restaurant"
    assert state.attributes["no_cook"] is True


async def test_unknown_when_nothing_planned(hass: HomeAssistant, entry) -> None:
    await _setup(hass, entry)
    assert hass.states.get(ENTITY).state == "unknown"


async def test_uploaded_photo_not_in_attributes(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write(config_dir, RECIPES_FILE, [{**RECIPE, "image": "data:image/jpeg;base64," + "A" * 5000}])
    write(config_dir, PLANNING_FILE, today_plan(dinner="r1"))
    await _setup(hass, entry)
    assert hass.states.get(ENTITY).attributes["image"] is None


async def test_follows_planning_changes(hass: HomeAssistant, config_dir: Path, entry, hass_client) -> None:
    write(config_dir, RECIPES_FILE, [RECIPE])
    await _setup(hass, entry)
    today = dt_util.now().date()
    days = {d: {} for d in DAYS}
    days[DAYS[today.weekday()]] = {"dinner": "r1"}
    client = await hass_client()
    resp = await client.put(f"/api/meal_planner/planning/{week_key(today)}", json={"days": days})
    assert resp.status == 200
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "Stoofvlees met frietjes"


async def test_new_day_at_midnight(hass: HomeAssistant, config_dir: Path, entry, freezer: FrozenDateTimeFactory) -> None:
    start = dt_util.now().replace(hour=23, minute=59, second=0, microsecond=0)
    freezer.move_to(start)
    tomorrow = (start + timedelta(days=1)).date()
    plan = today_plan(dinner="r1")
    tdays = plan.setdefault(week_key(tomorrow), {"days": {d: {} for d in DAYS}})["days"]
    tdays[DAYS[tomorrow.weekday()]] = {"nocook": "🛋️ Restjes"}
    write(config_dir, RECIPES_FILE, [RECIPE])
    write(config_dir, PLANNING_FILE, plan)
    await _setup(hass, entry)
    assert hass.states.get(ENTITY).state == "Stoofvlees met frietjes"
    freezer.move_to(start + timedelta(minutes=1, seconds=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "🛋️ Restjes"


async def test_damaged_file_makes_sensor_unavailable(hass: HomeAssistant, config_dir: Path, entry) -> None:
    (config_dir / PLANNING_FILE).write_text("{kapot", encoding="utf-8")
    await _setup(hass, entry)
    assert hass.states.get(ENTITY).state == "unavailable"
    assert (config_dir / PLANNING_FILE).read_text(encoding="utf-8") == "{kapot"  # never overwritten
