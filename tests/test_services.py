"""Actions add_recipe and get_todays_dinner."""
import json
from pathlib import Path

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.meal_planner.const import DOMAIN, PLANNING_FILE, RECIPES_FILE

from .conftest import RECIPE, today_plan, write


async def test_add_recipe(hass: HomeAssistant, config_dir: Path, loaded) -> None:
    await hass.services.async_call(DOMAIN, "add_recipe", {"name": "Spaghetti", "description": "snel"}, blocking=True)
    recipes = json.loads((config_dir / RECIPES_FILE).read_text(encoding="utf-8"))
    assert [(r["name"], r["description"]) for r in recipes] == [("Spaghetti", "snel")]


async def test_add_recipe_empty_name(hass: HomeAssistant, loaded) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "add_recipe", {"name": "   "}, blocking=True)
    assert err.value.translation_key == "empty_name"


async def test_get_todays_dinner(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write(config_dir, RECIPES_FILE, [RECIPE])
    write(config_dir, PLANNING_FILE, today_plan(dinner="r1"))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    response = await hass.services.async_call(DOMAIN, "get_todays_dinner", {}, blocking=True, return_response=True)
    assert response["recipe"]["name"] == "Stoofvlees met frietjes"


async def test_actions_when_not_loaded(hass: HomeAssistant, loaded) -> None:
    assert await hass.config_entries.async_unload(loaded.entry_id)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "get_todays_dinner", {}, blocking=True, return_response=True)
    assert err.value.translation_key == "not_loaded"
