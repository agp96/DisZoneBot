"""Configuration and constants for DisZoneBot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

USER_AGENT = "DisZoneBot/1.0"

DEFAULT_OVERPASS_MIRRORS: tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

CATEGORIES: dict[str, dict[str, Any]] = {
    "parking": {
        "es": "Plazas de Aparcamiento PMR",
        "en": "Disabled Parking Spots",
        "emoji": "♿",
        "travelmode": "driving",
    },
    "food": {
        "es": "Restaurantes y Bares accesibles",
        "en": "Accessible Restaurants & Bars",
        "emoji": "🍽️",
        "travelmode": "walking",
        "wm_cats": ["restaurant", "fastfood", "coffee", "pub", "bar"],
    },
    "toilets": {
        "es": "Baños adaptados",
        "en": "Accessible Toilets",
        "emoji": "🚻",
        "travelmode": "walking",
        "wm_cats": ["toilets"],
    },
    "shopping": {
        "es": "Tiendas y Supermercados accesibles",
        "en": "Accessible Shopping",
        "emoji": "🛒",
        "travelmode": "walking",
        "wm_cats": [
            "supermarket",
            "convenience_store",
            "clothes",
            "department_store",
            "books",
        ],
    },
    "leisure": {
        "es": "Cultura y Ocio accesible",
        "en": "Accessible Leisure & Culture",
        "emoji": "🏛️",
        "travelmode": "walking",
        "wm_cats": [
            "museum",
            "cinema",
            "theater",
            "attraction",
            "park",
            "sports_center",
        ],
    },
}


def _parse_int_tuple(raw: str | None, default: tuple[int, ...]) -> tuple[int, ...]:
    if not raw:
        return default
    values = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            values.append(int(part))
    return tuple(values) if values else default


def _parse_str_tuple(raw: str | None, default: tuple[str, ...]) -> tuple[str, ...]:
    if not raw:
        return default
    values = tuple(part.strip() for part in raw.split(",") if part.strip())
    return values or default


@dataclass(frozen=True)
class Settings:
    """Application runtime configuration."""

    telegram_token: str = ""
    admin_id: str | None = None
    wheelmap_token: str = ""
    data_dir: Path = BASE_DIR
    db_path: Path = BASE_DIR / "plazas.db"
    overpass_mirrors: tuple[str, ...] = DEFAULT_OVERPASS_MIRRORS
    parking_radii: tuple[int, ...] = (500, 2000)
    poi_radii: tuple[int, ...] = (1000, 3000)
    page_size: int = 5
    max_search_results: int = 50
    cluster_distance_m: float = 15.0
    duplicate_submission_distance_m: float = 15.0
    submission_rate_limit: int = 3
    submission_rate_window_sec: int = 600
    last_location_stale_sec: int = 1800
    overpass_cache_maxsize: int = 500
    overpass_cache_ttl: int = 3600
    geocode_cache_maxsize: int = 500
    geocode_cache_ttl: int = 3600
    results_cache_maxsize: int = 1000
    results_cache_ttl: int = 1800
    user_agent: str = USER_AGENT
    http_timeout: float = 15.0
    photon_url: str = "https://photon.komoot.io/api/"
    nominatim_url: str = "https://nominatim.openstreetmap.org/search"
    wheelmap_url: str = "https://accessibility.cloud/place-infos.json"

    @classmethod
    def from_env(cls, *, load_env: bool = True) -> Settings:
        """Build Settings from environment variables."""
        if load_env:
            load_dotenv()

        data_dir_raw = os.environ.get("DATA_DIR", "").strip()
        data_dir = Path(data_dir_raw) if data_dir_raw else BASE_DIR

        db_path_raw = os.environ.get("DB_PATH", "").strip()
        db_path = Path(db_path_raw) if db_path_raw else data_dir / "plazas.db"

        admin_raw = os.environ.get("ADMIN_ID", "").strip()
        admin_id = admin_raw or None

        return cls(
            telegram_token=os.environ.get("TELEGRAM_TOKEN", "").strip(),
            admin_id=admin_id,
            wheelmap_token=os.environ.get("WHEELMAP_TOKEN", "").strip(),
            data_dir=data_dir,
            db_path=db_path,
            overpass_mirrors=_parse_str_tuple(
                os.environ.get("OVERPASS_MIRRORS"), DEFAULT_OVERPASS_MIRRORS
            ),
            parking_radii=_parse_int_tuple(
                os.environ.get("PARKING_RADII"), (500, 2000)
            ),
            poi_radii=_parse_int_tuple(os.environ.get("POI_RADII"), (1000, 3000)),
            page_size=int(os.environ.get("PAGE_SIZE", "5")),
            max_search_results=int(os.environ.get("MAX_SEARCH_RESULTS", "50")),
            user_agent=os.environ.get("USER_AGENT", USER_AGENT).strip() or USER_AGENT,
        )
