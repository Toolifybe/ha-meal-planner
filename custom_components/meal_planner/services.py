"""Actions of the Meal Planner (registered once, they use the loaded config entry)."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .store import Store, loaded_store, todays_dinner
from .views import new_recipe


def _store(hass: HomeAssistant) -> Store:
    store = loaded_store(hass)
    if store is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return store


def async_setup_services(hass: HomeAssistant) -> None:
    async def handle_add_recipe(call: ServiceCall) -> None:
        store = _store(hass)
        recipe = new_recipe(dict(call.data))
        if not recipe["name"]:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="empty_name")
        await store.update(store.recipes, [], lambda recipes: recipes.append(recipe))
        store.fire("recipes")

    async def handle_todays_dinner(call: ServiceCall) -> ServiceResponse:
        return await todays_dinner(_store(hass))

    hass.services.async_register(
        DOMAIN, "add_recipe", handle_add_recipe,
        schema=vol.Schema({
            vol.Required("name"): str,
            vol.Optional("description", default=""): str,
        }),
    )
    hass.services.async_register(
        DOMAIN, "get_todays_dinner", handle_todays_dinner,
        supports_response=SupportsResponse.ONLY,
    )
