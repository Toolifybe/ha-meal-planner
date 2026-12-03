"""Setup, YAML import, one-time backup, unload/reload and data safety."""
import json
from pathlib import Path

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.meal_planner.const import BACKUP_DIR, DOMAIN, PLANNING_FILE, RECIPES_FILE

from .conftest import RECIPE, today_plan, write


async def test_yaml_is_imported_with_repair(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: None})
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml")


async def test_no_yaml_no_repair(hass: HomeAssistant, loaded) -> None:
    assert ir.async_get(hass).async_get_issue(DOMAIN, "deprecated_yaml") is None


async def test_v2_data_is_used_unchanged(hass: HomeAssistant, config_dir: Path, entry, hass_client) -> None:
    write(config_dir, RECIPES_FILE, [RECIPE])
    write(config_dir, PLANNING_FILE, today_plan(dinner="r1"))
    before = {p.name: p.read_bytes() for p in config_dir.glob("meal_planner_*.json")}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = await hass_client()
    recipes = await (await client.get("/api/meal_planner/recipes")).json()
    assert [r["name"] for r in recipes] == ["Stoofvlees met frietjes"]
    # Reading must not rewrite the files
    assert {p.name: p.read_bytes() for p in config_dir.glob("meal_planner_*.json")} == before


async def test_backup_made_once_and_never_overwritten(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write(config_dir, RECIPES_FILE, [RECIPE])
    (config_dir / (RECIPES_FILE + ".bak")).write_text("[]", encoding="utf-8")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    backup = config_dir / BACKUP_DIR
    assert sorted(p.name for p in backup.iterdir()) == [RECIPES_FILE, RECIPES_FILE + ".bak"]
    original = (backup / RECIPES_FILE).read_bytes()

    write(config_dir, RECIPES_FILE, [])  # later change
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (backup / RECIPES_FILE).read_bytes() == original


async def test_no_backup_without_data(hass: HomeAssistant, config_dir: Path, loaded) -> None:
    assert not (config_dir / BACKUP_DIR).exists()


async def test_unload_and_reload(hass: HomeAssistant, loaded, hass_client) -> None:
    client = await hass_client()
    assert (await client.get("/api/meal_planner/recipes")).status == 200
    assert await hass.config_entries.async_unload(loaded.entry_id)
    await hass.async_block_till_done()
    assert loaded.state is ConfigEntryState.NOT_LOADED
    resp = await client.get("/api/meal_planner/recipes")
    assert resp.status == 503
    assert await hass.config_entries.async_setup(loaded.entry_id)
    await hass.async_block_till_done()
    assert (await client.get("/api/meal_planner/recipes")).status == 200


async def test_remove_keeps_data(hass: HomeAssistant, config_dir: Path, entry) -> None:
    write(config_dir, RECIPES_FILE, [RECIPE])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert json.loads((config_dir / RECIPES_FILE).read_text(encoding="utf-8")) == [RECIPE]


async def test_card_resource_and_static_file(hass: HomeAssistant, loaded, hass_client) -> None:
    client = await hass_client()
    resp = await client.get("/meal_planner/meal-planner-card.js")
    assert resp.status == 200
    assert "MP_VERSION" in await resp.text()
