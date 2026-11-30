"""SQLite database management for parking spots and lightweight user preferences."""

from __future__ import annotations

import json
import math
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from diszone.spatial import haversine

_UNSET = object()

_VALID_USER_COLUMNS = frozenset(
    {"lang", "mode", "last_location", "last_location_ts", "updated_at"}
)


class Database:
    """Lightweight SQLite persistence wrapper using safe context managers and WAL."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def get_connection(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection with transaction handling and guaranteed close."""
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create schema tables and indexes if they do not exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self.get_connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS plazas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ciudad TEXT,
                    lat REAL,
                    lon REAL,
                    fuente TEXT,
                    estado TEXT DEFAULT 'verificada'
                )
                """
            )
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(plazas)").fetchall()
            }
            if "estado" not in columns:
                conn.execute(
                    "ALTER TABLE plazas ADD COLUMN estado TEXT DEFAULT 'verificada'"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_plazas_lat_lon ON plazas (lat, lon)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_plazas_estado ON plazas (estado)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    lang TEXT,
                    mode TEXT DEFAULT 'parking',
                    last_location TEXT,
                    last_location_ts REAL,
                    updated_at REAL
                )
                """
            )

    def get_verified_plazas(self) -> list[tuple[int, str, float, float, str]]:
        """Fetch all verified parking spots from SQLite."""
        if not self.db_path.exists():
            return []
        with self.get_connection() as conn:
            rows = conn.execute(
                "SELECT id, ciudad, lat, lon, fuente "
                "FROM plazas WHERE estado = 'verificada'"
            ).fetchall()
        return [
            (
                int(r["id"]),
                str(r["ciudad"] or ""),
                float(r["lat"]),
                float(r["lon"]),
                str(r["fuente"] or ""),
            )
            for r in rows
            if r["lat"] is not None and r["lon"] is not None
        ]

    def add_pending_plaza(
        self, ciudad: str, lat: float, lon: float, fuente: str
    ) -> int:
        """Insert a community-submitted parking spot with pending status."""
        with self.get_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) "
                "VALUES (?, ?, ?, ?, ?)",
                (ciudad, float(lat), float(lon), fuente, "pendiente"),
            )
            return int(cursor.lastrowid)

    def update_plaza_estado(self, plaza_id: int, estado: str) -> bool:
        """Update moderation status ('verificada' or 'rechazada') of a plaza."""
        if estado not in {"verificada", "rechazada", "pendiente"}:
            raise ValueError(f"Estado inválido: {estado}")
        with self.get_connection() as conn:
            cursor = conn.execute(
                "UPDATE plazas SET estado = ? WHERE id = ?",
                (estado, int(plaza_id)),
            )
            return cursor.rowcount > 0

    def has_nearby_plaza(
        self, lat: float, lon: float, radius_m: float = 15.0
    ) -> bool:
        """Return True if a non-rejected spot exists within radius_m meters."""
        if not self.db_path.exists():
            return False
        dlat = radius_m / 111000.0 + 0.0005
        cos_lat = max(abs(math.cos(math.radians(lat))), 0.1)
        dlon = radius_m / (111000.0 * cos_lat) + 0.0005

        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT lat, lon
                FROM plazas
                WHERE estado != 'rechazada'
                  AND lat BETWEEN ? AND ?
                  AND lon BETWEEN ? AND ?
                """,
                (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
            ).fetchall()

        return any(
            haversine(lat, lon, float(r["lat"]), float(r["lon"])) < radius_m
            for r in rows
            if r["lat"] is not None and r["lon"] is not None
        )

    def get_stats(self) -> dict[str, int]:
        """Return summary statistics for the admin panel."""
        with self.get_connection() as conn:
            verified = conn.execute(
                "SELECT COUNT(*) FROM plazas WHERE estado = 'verificada'"
            ).fetchone()[0]
            pending = conn.execute(
                "SELECT COUNT(*) FROM plazas WHERE estado = 'pendiente'"
            ).fetchone()[0]
            cities = conn.execute(
                "SELECT COUNT(DISTINCT ciudad) FROM plazas"
            ).fetchone()[0]
        return {
            "verified": int(verified),
            "pending": int(pending),
            "cities": int(cities),
        }

    def get_user_prefs(self, user_id: int) -> dict[str, Any] | None:
        """Load minimal persisted preferences for a user."""
        if not self.db_path.exists():
            return None
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT user_id, lang, mode, last_location, last_location_ts
                FROM users
                WHERE user_id = ?
                """,
                (int(user_id),),
            ).fetchone()
        if row is None:
            return None

        parsed_loc: tuple[float, float] | None = None
        raw_loc = row["last_location"]
        if raw_loc:
            try:
                coords = json.loads(raw_loc)
                if isinstance(coords, (list, tuple)) and len(coords) == 2:
                    parsed_loc = (float(coords[0]), float(coords[1]))
            except (ValueError, TypeError):
                parsed_loc = None

        return {
            "user_id": int(row["user_id"]),
            "lang": row["lang"],
            "mode": row["mode"] or "parking",
            "last_location": parsed_loc,
            "last_location_ts": (
                float(row["last_location_ts"])
                if row["last_location_ts"] is not None
                else None
            ),
        }

    def upsert_user_prefs(
        self,
        user_id: int,
        *,
        lang: Any = _UNSET,
        mode: Any = _UNSET,
        last_location: Any = _UNSET,
        last_location_ts: Any = _UNSET,
    ) -> None:
        """Insert or partially update user preferences in SQLite."""
        fields: dict[str, Any] = {"updated_at": time.time()}
        if lang is not _UNSET:
            fields["lang"] = lang
        if mode is not _UNSET:
            fields["mode"] = mode
        if last_location is not _UNSET:
            if last_location is None:
                fields["last_location"] = None
            else:
                fields["last_location"] = json.dumps(
                    [float(last_location[0]), float(last_location[1])]
                )
        if last_location_ts is not _UNSET:
            fields["last_location_ts"] = (
                float(last_location_ts) if last_location_ts is not None else None
            )

        for col in fields:
            if col not in _VALID_USER_COLUMNS:
                raise ValueError(f"Unsupported column: {col}")

        columns = ["user_id", *fields.keys()]
        placeholders = ", ".join("?" for _ in columns)
        col_list = ", ".join(columns)
        updates = ", ".join(f"{col} = excluded.{col}" for col in fields)
        values = [int(user_id), *fields.values()]

        with self.get_connection() as conn:
            conn.execute(
                f"""
                INSERT INTO users ({col_list})
                VALUES ({placeholders})
                ON CONFLICT(user_id) DO UPDATE SET {updates}
                """,
                values,
            )
