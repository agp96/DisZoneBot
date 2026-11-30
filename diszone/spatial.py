"""Spatial indexing (cKDTree), geodesic distance, deduplication, and clustering."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import sqlite3
from pathlib import Path
from typing import Any

from scipy.spatial import cKDTree

from diszone.i18n import get_text

logger = logging.getLogger(__name__)

R_EARTH = 6371000.0


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    a = min(1.0, max(0.0, a))
    return 2.0 * R_EARTH * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def latlon_to_cartesian(lat: float, lon: float) -> tuple[float, float, float]:
    """Convert latitude/longitude degrees to 3D ECEF spherical coordinates."""
    lat_rad = math.radians(lat)
    lon_rad = math.radians(lon)
    cos_lat = math.cos(lat_rad)
    return (
        R_EARTH * cos_lat * math.cos(lon_rad),
        R_EARTH * cos_lat * math.sin(lon_rad),
        R_EARTH * math.sin(lat_rad),
    )


class SpatialIndex:
    """In-memory cKDTree spatial index backed by SQLite verified spots."""

    def __init__(self, db_or_path: Any, *, autoload: bool = True) -> None:
        if hasattr(db_or_path, "db_path"):
            self._db = db_or_path
            self.db_path = Path(db_or_path.db_path)
        else:
            self._db = None
            self.db_path = Path(db_or_path)

        self.tree: cKDTree | None = None
        self.plazas: list[tuple[int, str, float, float, str]] = []
        self.last_mtime: float = 0.0
        self._lock = asyncio.Lock()

        if autoload:
            self.load_data()

    def _fetch_verified_rows(self) -> list[tuple[int, str, float, float, str]]:
        if self._db is not None:
            return self._db.get_verified_plazas()
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        try:
            rows = conn.execute(
                "SELECT id, ciudad, lat, lon, fuente "
                "FROM plazas WHERE estado = 'verificada'"
            ).fetchall()
            return [
                (
                    int(r[0]),
                    str(r[1] or ""),
                    float(r[2]),
                    float(r[3]),
                    str(r[4] or ""),
                )
                for r in rows
                if r[2] is not None and r[3] is not None
            ]
        finally:
            conn.close()

    def load_data(self) -> None:
        """Load verified spots into cKDTree and record DB modification time."""
        if not self.db_path.exists():
            self.tree = None
            self.plazas = []
            self.last_mtime = 0.0
            return

        try:
            current_mtime = os.path.getmtime(self.db_path)
            rows = self._fetch_verified_rows()
            if not rows:
                self.tree = None
                self.plazas = []
                self.last_mtime = current_mtime
                logger.info("KDTree vacío: no hay plazas verificadas.")
                return

            coords = [latlon_to_cartesian(r[2], r[3]) for r in rows]
            self.tree = cKDTree(coords)
            self.plazas = rows
            self.last_mtime = current_mtime
            logger.info("KDTree inicializado con %d plazas.", len(rows))
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.error("Error cargando SpatialIndex desde SQLite: %s", exc)

    def check_reload(self) -> bool:
        """Reload index synchronously if the SQLite file has changed."""
        if not self.db_path.exists():
            if self.tree is not None or self.plazas:
                self.tree = None
                self.plazas = []
                self.last_mtime = 0.0
                return True
            return False

        current_mtime = os.path.getmtime(self.db_path)
        if current_mtime > self.last_mtime:
            self.load_data()
            return True
        return False

    async def reload_async(self) -> None:
        """Force a non-blocking reload of the cKDTree using a worker thread."""
        async with self._lock:
            await asyncio.to_thread(self.load_data)

    async def check_reload_async(self) -> bool:
        """Non-blocking check and reload when SQLite mtime advances."""
        if not self.db_path.exists():
            if self.tree is not None or self.plazas:
                async with self._lock:
                    self.tree = None
                    self.plazas = []
                    self.last_mtime = 0.0
                return True
            return False

        current_mtime = os.path.getmtime(self.db_path)
        if current_mtime > self.last_mtime:
            async with self._lock:
                if os.path.exists(self.db_path) and (
                    os.path.getmtime(self.db_path) > self.last_mtime
                ):
                    await asyncio.to_thread(self.load_data)
                    return True
        return False

    def _query_tree(
        self, lat: float, lon: float, radius: float, *, lang: str = "es"
    ) -> list[dict[str, Any]]:
        tree = self.tree
        plazas = self.plazas
        if tree is None or not plazas:
            return []

        cart = latlon_to_cartesian(lat, lon)
        theta = min(math.pi, max(0.0, radius / R_EARTH))
        chord = 2.0 * R_EARTH * math.sin(theta / 2.0)
        indices = tree.query_ball_point(cart, r=chord)

        results: list[dict[str, Any]] = []
        for idx in indices:
            pid, ciudad, plat, plon, fuente = plazas[idx]
            dist = haversine(lat, lon, plat, plon)
            if dist <= radius:
                results.append(
                    {
                        "id": pid,
                        "name": get_text(
                            lang, "local_spot_name", ciudad=ciudad or "Local"
                        ),
                        "lat": plat,
                        "lon": plon,
                        "cat_emoji": "♿",
                        "info": fuente,
                        "source": "local",
                        "_dist": dist,
                    }
                )
        results.sort(key=lambda item: item["_dist"])
        return results

    def query(
        self, lat: float, lon: float, radius: float, *, lang: str = "es"
    ) -> list[dict[str, Any]]:
        """Query verified spots synchronously within radius meters."""
        self.check_reload()
        return self._query_tree(lat, lon, radius, lang=lang)

    async def query_async(
        self, lat: float, lon: float, radius: float, *, lang: str = "es"
    ) -> list[dict[str, Any]]:
        """Query verified spots without blocking the asyncio event loop."""
        await self.check_reload_async()
        return await asyncio.to_thread(self._query_tree, lat, lon, radius, lang=lang)


def deduplicate_spots(
    spots: list[dict[str, Any]], min_dist_m: float = 5.0
) -> list[dict[str, Any]]:
    """Deduplicate spots closer than min_dist_m, keeping the nearest one."""
    ordered = sorted(spots, key=lambda item: item.get("_dist", 0.0))
    unique: list[dict[str, Any]] = []
    for spot in ordered:
        if not any(
            haversine(spot["lat"], spot["lon"], exist["lat"], exist["lon"]) < min_dist_m
            for exist in unique
        ):
            unique.append(dict(spot))
    return unique


def cluster_spots(
    spots: list[dict[str, Any]], max_dist_m: float = 15.0
) -> list[dict[str, Any]]:
    """Group contiguous spots within max_dist_m into clusters with total count."""
    ordered = sorted(
        spots,
        key=lambda item: (
            item.get("_dist", 0.0),
            0 if item.get("source") != "osm" else 1,
        ),
    )
    clusters: list[dict[str, Any]] = []
    for spot in ordered:
        spot_count = max(1, int(spot.get("count", 1)))
        matched_cluster: dict[str, Any] | None = None
        for cluster in clusters:
            if (
                haversine(spot["lat"], spot["lon"], cluster["lat"], cluster["lon"])
                < max_dist_m
            ):
                matched_cluster = cluster
                break

        if matched_cluster is None:
            entry = dict(spot)
            entry["count"] = spot_count
            clusters.append(entry)
        else:
            matched_cluster["count"] += spot_count
            # Prefer richer local metadata when clustering an OSM anchor with a nearby local spot
            if (
                matched_cluster.get("source") == "osm"
                and spot.get("source") != "osm"
            ):
                matched_cluster["name"] = spot.get("name", matched_cluster.get("name"))
                matched_cluster["info"] = spot.get("info", matched_cluster.get("info"))
                matched_cluster["source"] = spot.get("source", "local")
                if "id" in spot:
                    matched_cluster["id"] = spot["id"]
    return clusters


def merge_parking(
    osm: list[dict[str, Any]],
    local: list[dict[str, Any]],
    max_res: int = 50,
    cluster_dist_m: float = 15.0,
) -> list[dict[str, Any]]:
    """Deduplicate local and OSM parking spots and cluster contiguous spots (<15 m)."""
    # 1. Remove exact/sub-meter DB duplicates inside local and OSM
    local_clean = deduplicate_spots(local, min_dist_m=1.0)
    osm_clean = deduplicate_spots(osm, min_dist_m=1.0)

    # 2. Drop OSM entries that map the exact same physical spot as a local entry (<5 m)
    osm_non_overlapping = [
        o
        for o in osm_clean
        if not any(
            haversine(o["lat"], o["lon"], loc["lat"], loc["lon"]) < 5.0
            for loc in local_clean
        )
    ]

    # 3. Group contiguous spots (<15 m) keeping nearest coordinate and total count
    combined = [*local_clean, *osm_non_overlapping]
    clustered = cluster_spots(combined, max_dist_m=cluster_dist_m)
    clustered.sort(key=lambda item: item.get("_dist", 0.0))
    return clustered[:max_res]
