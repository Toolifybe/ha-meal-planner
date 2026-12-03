"""Recipe import: read a recipe (JSON-LD) from a web page, only from public addresses."""
from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import re
from urllib.parse import urlsplit

_FRACTIONS = {"½": "1/2", "¼": "1/4", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8"}
_UNITS = sorted({
    "kg", "kilo", "g", "gr", "gram", "mg", "l", "liter", "dl", "cl", "ml",
    "el", "eetlepel", "eetlepels", "tl", "theelepel", "theelepels", "kl", "koffielepel", "koffielepels",
    "snuifje", "snuifjes", "snufje", "scheut", "scheutje", "scheutjes",
    "stuk", "stuks", "snede", "sneden", "plak", "plakken", "plakje", "plakjes",
    "takje", "takjes", "teen", "tenen", "teentje", "teentjes", "bosje", "bosjes", "bos",
    "blik", "blikje", "blikjes", "pak", "pakje", "pakjes", "zak", "zakje", "zakjes",
    "pot", "potje", "potjes", "kop", "kopje", "kopjes", "handje", "handvol", "bol", "bollen",
    "cup", "cups", "tbsp", "tsp", "oz", "lb",
}, key=len, reverse=True)
_NUM = r"\d+(?:[.,]\d+)?(?:\s+\d+/\d+)?|\d+/\d+"
_AMOUNT = rf"(?P<a>{_NUM})(?:\s*(?:-|–|tot|à)\s*(?P<b>{_NUM}))?"
_ING_UNIT = re.compile(rf"^{_AMOUNT}\s*(?P<unit>{'|'.join(_UNITS)})\.?(?=\s|$)\s*(?P<name>.*)$", re.IGNORECASE)
_ING_COUNT = re.compile(rf"^{_AMOUNT}\s+(?P<name>.+)$")


def _to_number(text):
    """'1,5' → 1.5, '1/2' → 0.5, '1 1/2' → 1.5."""
    total = 0.0
    for part in text.replace(",", ".").split():
        if "/" in part:
            num, den = part.split("/", 1)
            total += float(num) / float(den) if float(den) else 0
        else:
            total += float(part)
    return total


def _parse_ingredient(text):
    """Parse an ingredient line like '500 g gehakt' into structured data."""
    text = text.strip()
    for sym, frac in _FRACTIONS.items():
        text = re.sub(rf"(\d)\s*{sym}", rf"\1 {frac}", text).replace(sym, frac)
    for pattern, unit in ((_ING_UNIT, None), (_ING_COUNT, "stuk")):
        m = pattern.match(text)
        if not m or not m.group("name").strip():
            continue
        try:
            # a range like 2-3: take the highest, so you buy enough
            amount = _to_number(m.group("b") or m.group("a"))
        except (ValueError, ZeroDivisionError):
            amount = 0
        return {
            "name": m.group("name").strip(),
            "amount": round(amount, 2),
            "unit": unit or m.group("unit").lower(),
            "shop_category": "overige",
        }
    return {"name": text, "amount": 0, "unit": "", "shop_category": "overige"}


def _clean(text):
    """Plain text only: strip HTML tags, decode entities."""
    text = re.sub(r"<[^>]*>", " ", str(text or ""))
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return re.sub(r"\s+([.,;:!?])", r"\1", text)


def _is_recipe(node):
    t = node.get("@type")
    return t == "Recipe" or (isinstance(t, list) and "Recipe" in t)


def _find_recipe(node, depth=0):
    """Find the Recipe object anywhere in a JSON-LD block (@graph, lists, mainEntity...)."""
    if depth > 6:
        return None
    if isinstance(node, dict):
        if _is_recipe(node):
            return node
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return None
    for child in children:
        found = _find_recipe(child, depth + 1)
        if found:
            return found
    return None


def _collect_steps(node, out):
    """Steps can be strings, HowToStep, or HowToSection with sub-steps."""
    if isinstance(node, str):
        text = _clean(node)
        if text:
            out.append(text)
    elif isinstance(node, list):
        for child in node:
            _collect_steps(child, out)
    elif isinstance(node, dict):
        if node.get("itemListElement"):
            _collect_steps(node["itemListElement"], out)
        else:
            text = _clean(node.get("text") or node.get("name") or "")
            if text:
                out.append(text)


def _parse_duration(iso_duration):
    """Parse ISO 8601 duration like PT45M or PT1H30M to minutes."""
    if not isinstance(iso_duration, str):
        return 0
    match = re.match(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?", iso_duration)
    if not match:
        return 0
    return int(match.group(1) or 0) * 60 + int(match.group(2) or 0)


def parse_recipe_page(raw, url):
    blocks = re.findall(
        r"""<script[^>]+type=["']application/ld\+json["'][^>]*>(.*?)</script>""",
        raw, re.DOTALL | re.IGNORECASE)
    recipe_data = None
    for block in blocks:
        try:
            recipe_data = _find_recipe(json.loads(block.strip()))
        except ValueError:
            continue
        if recipe_data:
            break
    if not recipe_data:
        raise ValueError("Geen recept gevonden op deze pagina. Probeer een directe receptpagina.")

    image = None
    img = recipe_data.get("image")
    if isinstance(img, list) and img:
        img = img[0]
    if isinstance(img, str):
        image = img
    elif isinstance(img, dict):
        image = img.get("url")
    if not (isinstance(image, str) and image.startswith(("http://", "https://"))):
        image = None

    ingredients = []
    for line in recipe_data.get("recipeIngredient") or []:
        line = _clean(line)
        if line:
            ingredients.append(_parse_ingredient(line))

    steps = []
    _collect_steps(recipe_data.get("recipeInstructions") or [], steps)

    prep = _parse_duration(recipe_data.get("prepTime"))
    cook = _parse_duration(recipe_data.get("cookTime"))
    if not prep and not cook:
        cook = _parse_duration(recipe_data.get("totalTime"))

    description = _clean(recipe_data.get("description"))
    return {
        "name": _clean(recipe_data.get("name")),
        "description": description[:200],
        "category": "avondeten",
        "servings": 4,
        "prep_time": prep,
        "cook_time": cook,
        "difficulty": "medium",
        "source_url": url,
        "image": image,
        "tags": [],
        "ingredients": ingredients,
        "steps": steps,
    }


class BlockedUrlError(ValueError):
    """The import URL points to the local network or the HA machine itself."""


async def check_public_url(url: str) -> None:
    """Only fetch pages on the internet: every address the host name resolves to must
    be public, so the import cannot be used to reach devices on the home network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedUrlError("Geef een volledige link op (https://...)")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or None)
    except OSError as err:
        raise ValueError("Kon de pagina niet ophalen. Probeer een andere URL.") from err
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise BlockedUrlError("Links naar het lokale netwerk worden niet opgehaald")
