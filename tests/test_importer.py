"""Recipe import: JSON-LD parsing and refusing local addresses."""
import pytest

from homeassistant.core import HomeAssistant

from custom_components.meal_planner.importer import BlockedUrlError, check_public_url, parse_recipe_page

PAGE = """<html><head><script type="application/ld+json">
{"@context": "https://schema.org", "@type": "Recipe", "name": "Vol-au-vent",
 "recipeIngredient": ["500 g kip", "2 el bloem"], "recipeInstructions": [{"@type": "HowToStep", "text": "Kook de kip."}],
 "prepTime": "PT20M", "recipeYield": "4"}
</script></head></html>"""


def test_parse_recipe_page() -> None:
    recipe = parse_recipe_page(PAGE, "https://example.com/vol-au-vent")
    assert recipe["name"] == "Vol-au-vent"
    assert recipe["ingredients"][0]["name"] == "kip"
    assert recipe["steps"] == ["Kook de kip."]


def test_parse_page_without_recipe() -> None:
    with pytest.raises(ValueError):
        parse_recipe_page("<html></html>", "https://example.com")


@pytest.mark.parametrize("url", [
    pytest.param("http://127.0.0.1/", id="loopback"),
    pytest.param("http://192.168.68.79:8123/", id="lan"),
    pytest.param("http://10.0.0.1/", id="private"),
    pytest.param("http://[::1]/", id="ipv6-loopback"),
    pytest.param("http://169.254.169.254/", id="link-local"),
    pytest.param("ftp://example.com/", id="ftp"),
])
async def test_local_addresses_refused(url: str) -> None:
    with pytest.raises(BlockedUrlError):
        await check_public_url(url)


async def test_import_view_refuses_local(hass: HomeAssistant, loaded, hass_client) -> None:
    client = await hass_client()
    resp = await client.post("/api/meal_planner/import_recipe", json={"url": "http://192.168.68.79:8123/"})
    assert "lokale netwerk" in (await resp.json())["error"]
