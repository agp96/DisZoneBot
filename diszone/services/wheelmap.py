"""Accessibility Cloud / Wheelmap API client with defensive parsing."""

from __future__ import annotations

import logging
import math
from typing import Any

import httpx

from diszone.config import USER_AGENT
from diszone.i18n import get_text
from diszone.spatial import haversine

logger = logging.getLogger(__name__)

DEFAULT_WHEELMAP_URL = "https://accessibility.cloud/place-infos.json"


def _extract_localized_text(value: Any, *, lang: str, fallback: str) -> str:
    """Resolve string or multilingual dict safely."""
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned if cleaned else fallback

    if isinstance(value, dict):
        for key in (lang, "en", "es"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        for key, candidate in value.items():
            if (
                isinstance(key, str)
                and key.lower().startswith(lang.lower())
                and isinstance(candidate, str)
                and candidate.strip()
            ):
                return candidate.strip()
        for candidate in value.values():
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return fallback

    return fallback


def _extract_point_coords(geom: Any) -> tuple[float, float] | None:
    """Extract valid (lat, lon) from a GeoJSON Point geometry, discarding (0, 0)."""
    if not isinstance(geom, dict) or geom.get("type") != "Point":
        return None
    coords = geom.get("coordinates")
    if not isinstance(coords, (list, tuple)) or len(coords) < 2:
        return None

    raw_lon, raw_lat = coords[0], coords[1]
    if isinstance(raw_lon, bool) or isinstance(raw_lat, bool):
        return None
    if not isinstance(raw_lon, (int, float)) or not isinstance(raw_lat, (int, float)):
        return None

    plon = float(raw_lon)
    plat = float(raw_lat)
    if not (math.isfinite(plat) and math.isfinite(plon)):
        return None
    if not (-90.0 <= plat <= 90.0 and -180.0 <= plon <= 180.0):
        return None
    if plat == 0.0 and plon == 0.0:
        return None
    return plat, plon


def parse_wheelmap_features(
    data: Any, lat: float, lon: float, *, lang: str = "es"
) -> list[dict[str, Any]]:
    """Defensively parse Accessibility Cloud GeoJSON FeatureCollection."""
    if not isinstance(data, dict):
        return []
    features = data.get("features")
    if not isinstance(features, list):
        return []

    unknown_name = get_text(lang, "unknown_place")
    wc_label = get_text(lang, "wheelchair_label")
    results: list[dict[str, Any]] = []

    for feature in features:
        if not isinstance(feature, dict):
            continue

        coords = _extract_point_coords(feature.get("geometry"))
        if coords is None:
            continue
        plat, plon = coords

        props = feature.get("properties")
        if not isinstance(props, dict):
            props = {}

        accessibility = props.get("accessibility")
        if not isinstance(accessibility, dict):
            accessibility = {}
        accessible_with = accessibility.get("accessibleWith")
        if not isinstance(accessible_with, dict):
            accessible_with = {}

        wheelchair_acc = accessible_with.get("wheelchair")
        if wheelchair_acc is False:
            continue

        status_emoji = "✅" if wheelchair_acc is True else "⚠️"
        name = _extract_localized_text(
            props.get("name"), lang=lang, fallback=unknown_name
        )
        cat_raw = _extract_localized_text(props.get("category"), lang=lang, fallback="")
        cat_text = cat_raw.capitalize() if cat_raw else ""

        info = (
            f"{cat_text} | {wc_label}: {status_emoji}"
            if cat_text
            else f"{wc_label}: {status_emoji}"
        )

        results.append(
            {
                "name": name,
                "lat": plat,
                "lon": plon,
                "cat_emoji": "📌",
                "info": info,
                "source": "wheelmap",
                "_dist": haversine(lat, lon, plat, plon),
            }
        )

    results.sort(key=lambda item: item["_dist"])
    return results


async def query_wheelmap(
    lat: float,
    lon: float,
    radius: int,
    categories: list[str],
    *,
    token: str,
    client: httpx.AsyncClient,
    lang: str = "es",
    url: str = DEFAULT_WHEELMAP_URL,
    user_agent: str = USER_AGENT,
) -> list[dict[str, Any]]:
    """Query Accessibility Cloud / Wheelmap API for accessible POIs."""
    if not token:
        logger.warning("WHEELMAP_TOKEN no configurado en variables de entorno.")
        return []

    params = {
        "appToken": token,
        "latitude": lat,
        "longitude": lon,
        "accuracy": radius,
        "includeCategories": ",".join(categories),
        "limit": 50,
    }
    headers = {"Accept": "application/json", "User-Agent": user_agent}

    try:
        response = await client.get(url, params=params, headers=headers, timeout=10.0)
        if response.status_code != 200:
            logger.warning("Wheelmap API returned HTTP %s", response.status_code)
            return []
        return parse_wheelmap_features(response.json(), lat, lon, lang=lang)
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.error("Error Wheelmap: %s", exc)
        return []
