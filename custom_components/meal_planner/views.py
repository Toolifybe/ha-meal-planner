"""HTTP API used by the card (/api/meal_planner/...)."""
from __future__ import annotations

import logging
import re
import uuid
from datetime import date
from urllib.parse import urljoin

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.util import dt as dt_util

from .const import DAYS, ITEM_FIELDS, MAX_REDIRECTS, MEAL_TYPES, RECIPE_FIELDS
from .importer import BlockedUrlError, check_public_url, parse_recipe_page
from .store import DataFileError, Store, empty_week, loaded_store, todays_dinner

_LOGGER = logging.getLogger(__name__)


def _store(request) -> Store:
    store = loaded_store(request.app["hass"])
    if store is None:
        raise web.HTTPServiceUnavailable(text='{"error": "Meal Planner is not loaded"}',
                                         content_type="application/json")
    return store


def _error_json(view, err):
    return view.json({"error": str(err)}, status_code=500)


def new_recipe(data: dict) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "name": str(data.get("name", "")).strip(),
        "description": data.get("description", ""),
        "category": data.get("category", "avondeten"),
        "tags": data.get("tags", []),
        "prep_time": data.get("prep_time", 0),
        "cook_time": data.get("cook_time", 0),
        "servings": data.get("servings", 4),
        "difficulty": data.get("difficulty", "medium"),
        "image": data.get("image", None),
        "source_url": data.get("source_url", ""),
        "ingredients": data.get("ingredients", []),
        "steps": data.get("steps", []),
        "created_at": dt_util.now().isoformat(),
        "last_cooked": None,
        "rating": data.get("rating", 0),
        "favourite": data.get("favourite", False),
    }


def _last_eaten(all_planning, today):
    """Last day (up to today) each recipe was planned as dinner.

    "Last eaten" used to be set the moment you planned a recipe, also for
    next week. Now it is derived from the planning itself.
    """
    last = {}
    for week, plan in all_planning.items():
        m = re.match(r"^(\d{4})-W(\d{2})$", str(week))
        if not m or not isinstance(plan, dict):
            continue
        days = plan.get("days") or {}
        for i, day in enumerate(DAYS):
            rid = (days.get(day) or {}).get("dinner")
            if not rid:
                continue
            try:
                when = date.fromisocalendar(int(m.group(1)), int(m.group(2)), i + 1)
            except ValueError:
                continue
            if when <= today and (rid not in last or when > last[rid]):
                last[rid] = when
    return last


# ─── Recipes ──────────────────────────────────────────────────────────
class RecipesView(HomeAssistantView):
    url = "/api/meal_planner/recipes"
    name = "api:meal_planner:recipes"
    requires_auth = True

    async def get(self, request):
        store = _store(request)
        try:
            recipes = await store.load(store.recipes, [])
            all_planning = await store.load(store.planning, {})
        except DataFileError as err:
            return _error_json(self, err)
        last = _last_eaten(all_planning, dt_util.now().date())
        for recipe in recipes:
            when = last.get(recipe.get("id"))
            recipe["last_cooked"] = when.isoformat() if when else None
        return self.json(recipes)

    async def post(self, request):
        store = _store(request)
        recipe = new_recipe(await request.json())
        try:
            await store.update(store.recipes, [], lambda recipes: recipes.append(recipe))
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("recipes")
        return self.json(recipe)


class RecipeDetailView(HomeAssistantView):
    url = "/api/meal_planner/recipes/{recipe_id}"
    name = "api:meal_planner:recipe_detail"
    requires_auth = True

    async def put(self, request, recipe_id):
        store = _store(request)
        body = await request.json()

        def change(recipes):
            for recipe in recipes:
                if recipe.get("id") == recipe_id:
                    for field in RECIPE_FIELDS:
                        if field in body:
                            recipe[field] = body[field]
                    return recipe
            return None

        try:
            recipe = await store.update(store.recipes, [], change)
        except DataFileError as err:
            return _error_json(self, err)
        if recipe is None:
            return self.json({"error": "not found"}, status_code=404)
        store.fire("recipes")
        return self.json(recipe)

    async def delete(self, request, recipe_id):
        store = _store(request)

        def change(recipes):
            recipes[:] = [r for r in recipes if r.get("id") != recipe_id]

        try:
            await store.update(store.recipes, [], change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("recipes")
        return self.json({"ok": True})


class PlanningView(HomeAssistantView):
    url = "/api/meal_planner/planning/{week}"
    name = "api:meal_planner:planning"
    requires_auth = True

    async def get(self, request, week):
        store = _store(request)
        try:
            all_planning = await store.load(store.planning, {})
        except DataFileError as err:
            return _error_json(self, err)
        return self.json(all_planning.get(week, empty_week()))

    async def put(self, request, week):
        store = _store(request)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get("days"), dict):
            return self.json({"error": "invalid planning"}, status_code=400)

        def change(all_planning):
            all_planning[week] = body

        try:
            await store.update(store.planning, {}, change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("planning", week)
        return self.json(body)


# ─── Shopping ─────────────────────────────────────────────────────────
def _key(name):
    return str(name or "").lower().strip()


def _empty_shopping(week):
    return {"week": week, "items": [], "extra_items": [], "removed": []}


class ShoppingView(HomeAssistantView):
    url = "/api/meal_planner/shopping/{week}"
    name = "api:meal_planner:shopping"
    requires_auth = True

    async def get(self, request, week):
        store = _store(request)
        try:
            all_shopping = await store.load(store.shopping, {})
        except DataFileError as err:
            return _error_json(self, err)
        return self.json(all_shopping.get(week, _empty_shopping(week)))

    async def post(self, request, week):
        """Generate the shopping list from the week planning."""
        store = _store(request)
        try:
            recipes = await store.load(store.recipes, [])
            all_planning = await store.load(store.planning, {})
        except DataFileError as err:
            return _error_json(self, err)

        week_plan = all_planning.get(week, empty_week())
        recipes_map = {r.get("id"): r for r in recipes}

        merged = {}
        for day_data in (week_plan.get("days") or {}).values():
            if not isinstance(day_data, dict):
                continue
            try:
                servings = float(day_data.get("servings") or 4)
            except (TypeError, ValueError):
                servings = 4
            for meal_type in MEAL_TYPES:
                recipe = recipes_map.get(day_data.get(meal_type))
                if not recipe:
                    continue
                try:
                    factor = servings / float(recipe.get("servings") or 4)
                except (TypeError, ValueError, ZeroDivisionError):
                    factor = 1
                for ing in recipe.get("ingredients", []):
                    name = str(ing.get("name") or "").strip()
                    if not name:
                        continue
                    unit = str(ing.get("unit") or "").strip()
                    try:
                        amount = float(ing.get("amount") or 0) * factor
                    except (TypeError, ValueError):
                        amount = 0
                    key = (_key(name), unit.lower())
                    if key in merged:
                        merged[key]["amount"] += amount
                    else:
                        merged[key] = {
                            "name": name,
                            "amount": amount,
                            "unit": unit,
                            "shop_category": ing.get("shop_category") or "overige",
                        }

        def change(all_shopping):
            existing = all_shopping.get(week) or _empty_shopping(week)
            removed = set(existing.get("removed", []))
            previous = {}
            for item in existing.get("items", []):
                previous.setdefault((_key(item.get("name")), str(item.get("unit") or "").lower()), item)
                previous.setdefault((_key(item.get("name")), None), item)
            items = []
            for key, item in merged.items():
                if key[0] in removed:
                    continue  # removed by hand earlier: stays removed
                old = previous.get(key) or previous.get((key[0], None))
                item["amount"] = round(item["amount"], 1)
                item["id"] = old["id"] if old and old.get("id") else str(uuid.uuid4())
                item["checked"] = bool(old and old.get("checked"))
                items.append(item)
            shopping = {
                "week": week,
                "generated_at": dt_util.now().isoformat(),
                "items": items,
                "extra_items": existing.get("extra_items", []),
                "removed": sorted(removed),
            }
            all_shopping[week] = shopping
            return shopping

        try:
            shopping = await store.update(store.shopping, {}, change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("shopping", week)
        return self.json(shopping)

    async def put(self, request, week):
        """Replace the whole week (kept for older card versions)."""
        store = _store(request)
        body = await request.json()

        def change(all_shopping):
            all_shopping[week] = body

        try:
            await store.update(store.shopping, {}, change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("shopping", week)
        return self.json(body)


class ShoppingItemsView(HomeAssistantView):
    """Add extra items without overwriting what others changed meanwhile."""

    url = "/api/meal_planner/shopping/{week}/items"
    name = "api:meal_planner:shopping_items"
    requires_auth = True

    async def post(self, request, week):
        store = _store(request)
        body = await request.json()
        new_items = body.get("items", []) if isinstance(body, dict) else []

        def change(all_shopping):
            shopping = all_shopping.setdefault(week, _empty_shopping(week))
            extra = shopping.setdefault("extra_items", [])
            names = {_key(i.get("name")) for i in extra}
            for raw in new_items:
                name = str(raw.get("name") or "").strip()
                if not name or (body.get("skip_existing") and _key(name) in names):
                    continue
                item = {f: raw[f] for f in ITEM_FIELDS if f in raw}
                item.update({"id": "e_" + uuid.uuid4().hex[:12], "name": name,
                             "checked": bool(raw.get("checked", False))})
                item.setdefault("amount", 0)
                item.setdefault("unit", "")
                item.setdefault("shop_category", "overige")
                extra.append(item)
                names.add(_key(name))
            return shopping

        try:
            shopping = await store.update(store.shopping, {}, change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("shopping", week)
        return self.json(shopping)


class ShoppingItemView(HomeAssistantView):
    url = "/api/meal_planner/shopping/{week}/item/{item_id}"
    name = "api:meal_planner:shopping_item"
    requires_auth = True

    async def put(self, request, week, item_id):
        """Change one item (e.g. tick it off) without touching the others."""
        store = _store(request)
        body = await request.json()

        def change(all_shopping):
            shopping = all_shopping.setdefault(week, _empty_shopping(week))
            for lst in ("items", "extra_items"):
                for item in shopping.get(lst, []):
                    if item.get("id") == item_id:
                        for field in ITEM_FIELDS:
                            if field in body:
                                item[field] = body[field]
            return shopping

        try:
            shopping = await store.update(store.shopping, {}, change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("shopping", week)
        return self.json(shopping)

    async def delete(self, request, week, item_id):
        """Remove one item. Generated items are remembered as removed."""
        store = _store(request)

        def change(all_shopping):
            shopping = all_shopping.setdefault(week, _empty_shopping(week))
            removed = set(shopping.get("removed", []))
            for item in shopping.get("items", []):
                if item.get("id") == item_id:
                    removed.add(_key(item.get("name")))
            shopping["items"] = [i for i in shopping.get("items", []) if i.get("id") != item_id]
            shopping["extra_items"] = [i for i in shopping.get("extra_items", []) if i.get("id") != item_id]
            shopping["removed"] = sorted(removed)
            return shopping

        try:
            shopping = await store.update(store.shopping, {}, change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("shopping", week)
        return self.json(shopping)


class ImportRecipeView(HomeAssistantView):
    url = "/api/meal_planner/import_recipe"
    name = "api:meal_planner:import_recipe"
    requires_auth = True

    async def post(self, request):
        import aiohttp
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        hass = request.app["hass"]
        body = await request.json()
        url = str(body.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            return self.json({"error": "Geef een volledige link op (https://...)"})
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "nl-BE,nl;q=0.9,en;q=0.8",
        }
        try:
            # Redirects zelf volgen, zodat ook elke doorverwijzing gecontroleerd wordt.
            for _ in range(MAX_REDIRECTS + 1):
                await check_public_url(url)
                session = async_get_clientsession(hass)  # only once the address is allowed
                async with session.get(url, headers=headers, allow_redirects=False,
                                       timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                        url = urljoin(url, resp.headers["Location"])
                        continue
                    if resp.status != 200:
                        return self.json({"error": f"Pagina niet bereikbaar (HTTP {resp.status})"})
                    raw = await resp.text(errors="replace")
                    break
            else:
                return self.json({"error": "Te veel doorverwijzingen"})
            return self.json(parse_recipe_page(raw, url))
        except BlockedUrlError as err:
            _LOGGER.warning("Meal Planner: import of %s refused: %s", url, err)
            return self.json({"error": str(err)})
        except ValueError as err:
            return self.json({"error": str(err)})
        except Exception as err:  # network errors, timeouts
            _LOGGER.warning("Meal Planner: import of %s failed: %s", url, err)
            return self.json({"error": "Kon de pagina niet ophalen. Probeer een andere URL."})


# ─── Fixed products ───────────────────────────────────────────────────
class FixedProductsView(HomeAssistantView):
    url = "/api/meal_planner/fixed_products"
    name = "api:meal_planner:fixed_products"
    requires_auth = True

    async def get(self, request):
        store = _store(request)
        try:
            return self.json(await store.load(store.fixed, []))
        except DataFileError as err:
            return _error_json(self, err)

    async def put(self, request):
        store = _store(request)
        body = await request.json()
        if not isinstance(body, list):
            return self.json({"error": "invalid list"}, status_code=400)

        def change(products):
            products[:] = body

        try:
            await store.update(store.fixed, [], change)
        except DataFileError as err:
            return _error_json(self, err)
        store.fire("fixed")
        return self.json(body)


# ─── Today ────────────────────────────────────────────────────────────
class TodaysDinnerView(HomeAssistantView):
    url = "/api/meal_planner/today"
    name = "api:meal_planner:today"
    requires_auth = True

    async def get(self, request):
        try:
            return self.json(await todays_dinner(_store(request)))
        except DataFileError as err:
            return _error_json(self, err)


ALL_VIEWS = (RecipesView, RecipeDetailView, PlanningView, ShoppingView, ShoppingItemsView,
             ShoppingItemView, TodaysDinnerView, FixedProductsView, ImportRecipeView)
