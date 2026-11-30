"""Standalone, idempotent maintenance script to clean plazas.db.

Repairs UTF-8 mojibake (e.g. 'GijÃ³n' -> 'Gijón', 'Donostia-San SebastiÃ¡n')
and deduplicates coordinates closer than 5 meters.
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("clean_db")

R_EARTH = 6371000.0
DEFAULT_DEDUP_RADIUS_M = 5.0


@dataclass(frozen=True)
class CleanReport:
    """Summary of cleanup operations performed on the SQLite database."""

    mojibake_fixed: int
    duplicates_removed: int
    total_before: int
    total_after: int


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    a = min(1.0, max(0.0, a))
    return 2.0 * R_EARTH * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def fix_mojibake(text: str | None) -> str | None:
    """Repair UTF-8 strings wrongly decoded as latin-1/cp1252, idempotently."""
    if not text:
        return text
    current = text
    for _ in range(2):
        fixed: str | None = None
        for encoding in ("latin-1", "cp1252"):
            try:
                candidate = current.encode(encoding).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
            if candidate != current:
                fixed = candidate
                break
        if fixed is None:
            break
        current = fixed
    return current


def _row_priority(row: tuple[int, str, float, float, str, str]) -> tuple[int, int, int, int]:
    row_id, ciudad, _lat, _lon, fuente, estado = row
    status_rank = {"verificada": 0, "pendiente": 1, "rechazada": 2}.get(estado, 3)
    city_clean = (ciudad or "").strip()
    generic_city_rank = 1 if city_clean in {"", "Global", "Comunidad"} else 0
    osm_rank = 1 if "openstreetmap" in (fuente or "").lower() else 0
    return (status_rank, generic_city_rank, osm_rank, row_id)


def clean_database(
    db_path: Path | str,
    *,
    radius_m: float = DEFAULT_DEDUP_RADIUS_M,
    dry_run: bool = False,
) -> CleanReport:
    """Fix mojibake and remove near-duplicate (<radius_m) records idempotently."""
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"Database file not found: {path}")

    conn = sqlite3.connect(path, timeout=30.0)
    try:
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='plazas'"
        ).fetchone()
        if not table_exists:
            return CleanReport(0, 0, 0, 0)

        rows = conn.execute(
            "SELECT id, ciudad, lat, lon, fuente, estado FROM plazas ORDER BY id"
        ).fetchall()
        total_before = len(rows)

        # 1. Repair UTF-8 mojibake in ciudad and fuente
        mojibake_updates: list[tuple[str | None, str | None, int]] = []
        cleaned_rows: list[tuple[int, str, float, float, str, str]] = []
        for row_id, ciudad, lat, lon, fuente, estado in rows:
            fixed_ciudad = fix_mojibake(ciudad)
            fixed_fuente = fix_mojibake(fuente)
            if fixed_ciudad != ciudad or fixed_fuente != fuente:
                mojibake_updates.append((fixed_ciudad, fixed_fuente, row_id))
            cleaned_rows.append(
                (
                    int(row_id),
                    str(fixed_ciudad or ""),
                    float(lat),
                    float(lon),
                    str(fixed_fuente or ""),
                    str(estado or "verificada"),
                )
            )

        # 2. Deduplicate coordinates closer than radius_m using spatial grid hashing
        cell_deg = 0.00015
        grid: dict[tuple[int, int], list[tuple[float, float]]] = {}
        ids_to_delete: list[int] = []

        for row in sorted(cleaned_rows, key=_row_priority):
            row_id, _ciudad, lat, lon, _fuente, _estado = row
            gx = math.floor(lat / cell_deg)
            gy = math.floor(lon / cell_deg)

            is_dup = False
            for dx in (-1, 0, 1):
                for dy in (-2, -1, 0, 1, 2):
                    for kept_lat, kept_lon in grid.get((gx + dx, gy + dy), ()):
                        if _haversine_m(lat, lon, kept_lat, kept_lon) < radius_m:
                            is_dup = True
                            break
                    if is_dup:
                        break
                if is_dup:
                    break

            if is_dup:
                ids_to_delete.append(row_id)
            else:
                grid.setdefault((gx, gy), []).append((lat, lon))

        if not dry_run:
            with conn:
                if mojibake_updates:
                    conn.executemany(
                        "UPDATE plazas SET ciudad = ?, fuente = ? WHERE id = ?",
                        mojibake_updates,
                    )
                if ids_to_delete:
                    batch_size = 500
                    for i in range(0, len(ids_to_delete), batch_size):
                        batch = ids_to_delete[i : i + batch_size]
                        placeholders = ",".join("?" for _ in batch)
                        conn.execute(
                            f"DELETE FROM plazas WHERE id IN ({placeholders})",
                            batch,
                        )
            if ids_to_delete:
                conn.execute("VACUUM")

        total_after = total_before - len(ids_to_delete)
        return CleanReport(
            mojibake_fixed=len(mojibake_updates),
            duplicates_removed=len(ids_to_delete),
            total_before=total_before,
            total_after=total_after,
        )
    finally:
        conn.close()


def _default_db_path() -> Path:
    data_dir = os.environ.get("DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "plazas.db"
    return Path(__file__).resolve().parent.parent / "plazas.db"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Clean DisZoneBot SQLite database (mojibake + <5m deduplication)."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=_default_db_path(),
        help="Path to plazas.db",
    )
    parser.add_argument(
        "--radius",
        type=float,
        default=DEFAULT_DEDUP_RADIUS_M,
        help="Deduplication radius in meters (default: 5.0)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report changes without modifying the database",
    )
    args = parser.parse_args()

    report = clean_database(args.db, radius_m=args.radius, dry_run=args.dry_run)
    mode = "DRY-RUN" if args.dry_run else "APPLIED"
    logger.info(
        "[%s] DB=%s | mojibake_fixed=%d | duplicates_removed=%d | rows: %d -> %d",
        mode,
        args.db,
        report.mojibake_fixed,
        report.duplicates_removed,
        report.total_before,
        report.total_after,
    )


if __name__ == "__main__":
    main()
