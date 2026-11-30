"""Tests for SQLite persistence and scripts/clean_db.py."""

from __future__ import annotations

from diszone.db import Database
from scripts.clean_db import clean_database, fix_mojibake


def test_db_schema_wal_and_user_prefs(tmp_path):
    db = Database(tmp_path / "bot.db")
    db.init_db()

    with db.get_connection() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"

    db.upsert_user_prefs(100, lang="en", mode="food")
    prefs = db.get_user_prefs(100)
    assert prefs is not None
    assert prefs["lang"] == "en"
    assert prefs["mode"] == "food"
    assert prefs["last_location"] is None

    db.upsert_user_prefs(100, last_location=(40.4168, -3.7038), last_location_ts=1234.5)
    prefs2 = db.get_user_prefs(100)
    assert prefs2 is not None
    assert prefs2["lang"] == "en"
    assert prefs2["mode"] == "food"
    assert prefs2["last_location"] == (40.4168, -3.7038)
    assert prefs2["last_location_ts"] == 1234.5


def test_fix_mojibake_cases_and_idempotency():
    broken_gijon = "Gijón".encode().decode("latin-1")
    broken_donosti = "Donostia-San Sebastián".encode().decode("latin-1")
    assert broken_gijon == "GijÃ³n"
    assert broken_donosti == "Donostia-San SebastiÃ¡n"

    assert fix_mojibake(broken_gijon) == "Gijón"
    assert fix_mojibake(broken_donosti) == "Donostia-San Sebastián"
    # Idempotency on clean UTF-8 strings
    assert fix_mojibake("Gijón") == "Gijón"
    assert fix_mojibake("Donostia-San Sebastián") == "Donostia-San Sebastián"
    assert fix_mojibake("Málaga") == "Málaga"
    assert fix_mojibake(None) is None


def test_clean_database_repairs_mojibake_dedups_and_is_idempotent(tmp_path):
    db_path = tmp_path / "dirty.db"
    db = Database(db_path)
    db.init_db()

    with db.get_connection() as conn:
        # 1. Generic OSM spot vs municipal spot <5m apart (municipal must survive)
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Global", 43.544604, -5.662330, "OpenStreetMap (Global)", "verificada"),
        )
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("GijÃ³n", 43.544604, -5.662300, "PMUS GijÃ³n", "verificada"),
        )
        # 2. Mojibake without duplicate
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Donostia-San SebastiÃ¡n", 43.3183, -1.9812, "Ayto. Donostia", "verificada"),
        )
        # 3. Distinct spot >= 10 m from Donostia spot (must survive)
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Donostia-San Sebastián", 43.31845, -1.9812, "Ayto. Donostia", "verificada"),
        )

    report1 = clean_database(db_path)
    assert report1.mojibake_fixed == 2
    assert report1.duplicates_removed == 1
    assert report1.total_before == 4
    assert report1.total_after == 3

    rows = db.get_verified_plazas()
    cities = {r[1] for r in rows}
    assert cities == {"Gijón", "Donostia-San Sebastián"}
    assert all(r[4] != "OpenStreetMap (Global)" for r in rows)

    # Second run must be completely idempotent
    report2 = clean_database(db_path)
    assert report2.mojibake_fixed == 0
    assert report2.duplicates_removed == 0
    assert report2.total_after == 3
