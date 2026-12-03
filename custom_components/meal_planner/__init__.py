"""Meal Planner integration for Home Assistant.

Set up from Settings → Devices & services (config entry). The old `meal_planner:`
line in configuration.yaml is imported once and then shows a repair to remove it.

The data stays in /config/meal_planner_*.json, exactly as in v2: nothing is
converted. The first start of v3 copies those files to /config/meal_planner_backup_v2/.
"""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, EVENT
from .card import copy_frontend, register_card
from .services import async_setup_services
from .store import Store, backup_once
from .views import ALL_VIEWS

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR]

# `meal_planner:` (without options) is still accepted, only to import it.
CONFIG_SCHEMA = vol.Schema({vol.Optional(DOMAIN): vol.Any(None, dict)}, extra=vol.ALLOW_EXTRA)

type MealPlannerConfigEntry = ConfigEntry[Store]


@websocket_api.websocket_command({vol.Required("type"): "meal_planner/subscribe"})
@callback
def _ws_subscribe(hass, connection, msg):
    """Live updates for every logged-in user.

    Plain subscribe_events only allows admins to listen to custom events,
    so a readonly dashboard for a family member never got updates.
    """
    @callback
    def forward(event):
        connection.send_message(websocket_api.event_message(msg["id"], event.data))

    connection.subscriptions[msg["id"]] = hass.bus.async_listen(EVENT, forward)
    connection.send_result(msg["id"])


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Things that exist once per Home Assistant start: card, API, websocket, actions.

    HTTP views cannot be removed again, so they are registered here and look up the
    loaded config entry on every request (503 while it is not loaded).
    """
    # Old way (manual resource /local/community/...) keeps working for now
    await hass.async_add_executor_job(copy_frontend, hass)
    await register_card(hass)
    for view in ALL_VIEWS:
        hass.http.register_view(view())
    websocket_api.async_register_command(hass, _ws_subscribe)
    async_setup_services(hass)

    if DOMAIN in config:
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data={}))
        ir.async_create_issue(
            hass, DOMAIN, "deprecated_yaml", is_fixable=False, is_persistent=False,
            severity=ir.IssueSeverity.WARNING, translation_key="deprecated_yaml")
    else:
        ir.async_delete_issue(hass, DOMAIN, "deprecated_yaml")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MealPlannerConfigEntry) -> bool:
    try:
        folder = await hass.async_add_executor_job(backup_once, hass)
    except OSError as err:  # a failed backup must not stop the planner; the data itself is untouched
        _LOGGER.warning("Meal Planner: could not make the one-time backup (%s)", err)
    else:
        if folder:
            _LOGGER.info("Meal Planner: data files backed up to %s", folder)
    entry.runtime_data = Store(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.runtime_data.fire("reload")  # open cards fetch their data again
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MealPlannerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Removing the integration never deletes recipes, plans or shopping lists."""
    _LOGGER.info("Meal Planner removed; the data files /config/meal_planner_*.json are kept")
