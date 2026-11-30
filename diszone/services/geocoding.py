"""Text/address geocoding client using Photon with Nominatim fallback and TTL cache."""

from __future__ import annotations

import logging
import math
from typing import Any

import httpx
from cachetools import TTLCache

from diszone.config import USER_AGENT

logger = logging.getLogger(__name__)

DEFAULT_PHOTON_URL = "https://photon.komoot.io/api/"
DEFAULT_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


def _is_valid_latlon(lat: float, lon: float) -> bool:
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lon <= 180.0
        and not (lat == 0.0 and lon == 0.0)
    )


def _format_photon_display_name(props: dict[str, Any], fallback: str) -> str:
    street = props.get("street")
    housenumber = props.get("housenumber")
    street_part = (
        f"{street} {housenumber}".strip()
        if isinstance(street, str) and street.strip()
        else None
    )
    if street_part and not isinstance(housenumber, str):
        street_part = street.strip()

    locality = (
        props.get("city")
        or props.get("town")
        or props.get("village")
        or props.get("municipality")
    )
    candidates = [
        props.get("name"),
        street_part,
        locality,
        props.get("state"),
        props.get("country"),
    ]
    parts: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        if isinstance(item, str):
            text = item.strip()
            lowered = text.lower()
            if text and lowered not in seen:
                seen.add(lowered)
                parts.append(text)
    return ", ".join(parts) if parts else fallback


def parse_photon_response(data: Any, fallback_query: str = "") -> dict[str, Any] | None:
    """Parse Photon GeoJSON response into a normalized geocoding result."""
    if not isinstance(data, dict):
        return None
    features = data.get("features")
    if not isinstance(features, list):
        return None

    for feat in features:
        if not isinstance(feat, dict):
            continue
        geom = feat.get("geometry")
        if not isinstance(geom, dict) or geom.get("type") != "Point":
            continue
        coords = geom.get("coordinates")
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            continue
        raw_lon, raw_lat = coords[0], coords[1]
        if isinstance(raw_lon, bool) or isinstance(raw_lat, bool):
            continue
        if not isinstance(raw_lon, (int, float)) or not isinstance(raw_lat, (int, float)):
            continue
        lat, lon = float(raw_lat), float(raw_lon)
        if not _is_valid_latlon(lat, lon):
            continue

        props = feat.get("properties")
        if not isinstance(props, dict):
            props = {}
        display_name = _format_photon_display_name(props, fallback_query)
        return {
            "lat": lat,
            "lon": lon,
            "display_name": display_name,
            "source": "photon",
        }
    return None


def parse_nominatim_response(
    data: Any, fallback_query: str = ""
) -> dict[str, Any] | None:
    """Parse Nominatim JSON search response into a normalized geocoding result."""
    if not isinstance(data, list):
        return None
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            lat = float(item["lat"])
            lon = float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not _is_valid_latlon(lat, lon):
            continue
        display_name = str(item.get("display_name") or fallback_query).strip()
        return {
            "lat": lat,
            "lon": lon,
            "display_name": display_name or fallback_query,
            "source": "nominatim",
        }
    return None


async def geocode_text(
    query: str,
    *,
    client: httpx.AsyncClient,
    cache: TTLCache[str, dict[str, Any]],
    user_agent: str = USER_AGENT,
    lang: str = "es",
    photon_url: str = DEFAULT_PHOTON_URL,
    nominatim_url: str = DEFAULT_NOMINATIM_URL,
) -> dict[str, Any] | None:
    """Geocode free-text address using Photon first and Nominatim as fallback."""
    cleaned = query.strip()
    if not cleaned:
        return None

    cache_key = f"{cleaned.lower()}::{lang}"
    if cache_key in cache:
        return dict(cache[cache_key])

    headers = {"User-Agent": user_agent}

    # 1. Primary: Photon
    photon_params: dict[str, Any] = {"q": cleaned, "limit": 1}
    if lang in ("en", "de", "fr", "it"):
        photon_params["lang"] = lang
    try:
        resp = await client.get(
            photon_url, params=photon_params, headers=headers, timeout=10.0
        )
        if resp.status_code == 200:
            parsed = parse_photon_response(resp.json(), fallback_query=cleaned)
            if parsed is not None:
                cache[cache_key] = dict(parsed)
                return parsed
        else:
            logger.warning("Photon returned HTTP %s", resp.status_code)
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.warning("Error querying Photon: %s", exc)

    # 2. Fallback: Nominatim
    nominatim_params = {
        "q": cleaned,
        "format": "json",
        "limit": 1,
        "accept-language": lang,
    }
    try:
        resp = await client.get(
            nominatim_url, params=nominatim_params, headers=headers, timeout=10.0
        )
        if resp.status_code == 200:
            parsed = parse_nominatim_response(resp.json(), fallback_query=cleaned)
            if parsed is not None:
                cache[cache_key] = dict(parsed)
                return parsed
        else:
            logger.warning("Nominatim returned HTTP %s", resp.status_code)
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        logger.warning("Error querying Nominatim: %s", exc)

    return None
