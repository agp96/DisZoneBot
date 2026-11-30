"""OpenStreetMap Overpass API client with mirror fallback and TTL caching."""

from __future__ import annotations

import logging
import math
from typing import Any

import httpx
from cachetools import TTLCache

from diszone.config import DEFAULT_OVERPASS_MIRRORS, USER_AGENT
from diszone.i18n import get_text
from diszone.spatial import haversine

logger = logging.getLogger(__name__)


def build_overpass_query(lat: float, lon: float, radius: int) -> str:
    """Build Overpass QL query for disabled parking spaces and parking facilities."""
    return (
        "[out:json][timeout:10];\n"
        "(\n"
        f'  node["amenity"="parking_space"]["parking_space"="disabled"](around:{radius},{lat},{lon});\n'
        f'  way["amenity"="parking_space"]["parking_space"="disabled"](around:{radius},{lat},{lon});\n'
        f'  node["amenity"="parking_space"]["access"="disabled"](around:{radius},{lat},{lon});\n'
        f'  node["amenity"="parking"]["capacity:disabled"](around:{radius},{lat},{lon});\n'
        f'  way["amenity"="parking"]["capacity:disabled"](around:{radius},{lat},{lon});\n'
        ");\n"
        "out center body;\n"
    )


def _to_valid_coord(value: Any, *, min_val: float, max_val: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or not (min_val <= val <= max_val):
        return None
    return val


def parse_overpass_elements(data: Any) -> list[dict[str, Any]]:
    """Parse raw Overpass JSON elements into coordinate records without _dist."""
    if not isinstance(data, dict):
        return []
    elements = data.get("elements")
    if not isinstance(elements, list):
        return []

    parsed: list[dict[str, Any]] = []
    for elem in elements:
        if not isinstance(elem, dict):
            continue
        center = elem.get("center")
        if not isinstance(center, dict):
            center = {}

        raw_lat = center.get("lat")
        if raw_lat is None:
            raw_lat = elem.get("lat")

        raw_lon = center.get("lon")
        if raw_lon is None:
            raw_lon = elem.get("lon")

        if raw_lat is None or raw_lon is None:
            continue

        elat = _to_valid_coord(raw_lat, min_val=-90.0, max_val=90.0)
        elon = _to_valid_coord(raw_lon, min_val=-180.0, max_val=180.0)
        if elat is None or elon is None:
            continue

        parsed.append(
            {
                "id": elem.get("id"),
                "lat": elat,
                "lon": elon,
                "cat_emoji": "♿",
                "info": "OpenStreetMap",
                "source": "osm",
            }
        )
    return parsed


def _hydrate_overpass_results(
    raw_items: list[dict[str, Any]], lat: float, lon: float, lang: str
) -> list[dict[str, Any]]:
    spot_name = get_text(lang, "osm_spot_name")
    hydrated: list[dict[str, Any]] = []
    for item in raw_items:
        entry = dict(item)
        entry["name"] = spot_name
        entry["_dist"] = haversine(lat, lon, item["lat"], item["lon"])
        hydrated.append(entry)
    hydrated.sort(key=lambda item: item["_dist"])
    return hydrated


async def query_overpass(
    lat: float,
    lon: float,
    radius: int,
    *,
    client: httpx.AsyncClient,
    cache: TTLCache[str, list[dict[str, Any]]],
    mirrors: tuple[str, ...] = DEFAULT_OVERPASS_MIRRORS,
    user_agent: str = USER_AGENT,
    lang: str = "es",
) -> list[dict[str, Any]]:
    """Query Overpass mirrors with sequential fallback and _dist-free TTL caching."""
    cache_key = f"{round(lat, 3)}_{round(lon, 3)}_{radius}"
    if cache_key in cache:
        return _hydrate_overpass_results(cache[cache_key], lat, lon, lang)

    query = build_overpass_query(lat, lon, radius)
    headers = {"User-Agent": user_agent}

    for mirror in mirrors:
        try:
            response = await client.post(
                mirror,
                data={"data": query},
                headers=headers,
                timeout=15.0,
            )
            if response.status_code != 200:
                logger.warning(
                    "Overpass mirror %s returned HTTP %s", mirror, response.status_code
                )
                continue

            payload = response.json()
            if not isinstance(payload, dict) or "elements" not in payload:
                logger.warning("Overpass mirror %s returned invalid payload", mirror)
                continue

            raw_items = parse_overpass_elements(payload)
            cache[cache_key] = raw_items
            return _hydrate_overpass_results(raw_items, lat, lon, lang)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            logger.warning("Error querying Overpass mirror %s: %s", mirror, exc)

    return []
