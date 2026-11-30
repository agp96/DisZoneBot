"""Tests for SpatialIndex, haversine, deduplication, and <15 m clustering."""

from __future__ import annotations

import pytest

from diszone.db import Database
from diszone.spatial import (
    R_EARTH,
    SpatialIndex,
    cluster_spots,
    deduplicate_spots,
    haversine,
    merge_parking,
)


def test_haversine_and_earth_radius():
    assert R_EARTH == 6371000.0
    assert haversine(40.4168, -3.7038, 40.4168, -3.7038) == pytest.approx(0.0, abs=1e-6)
    # Antipodal points should not raise math domain errors
    dist = haversine(0.0, 0.0, 0.0, 180.0)
    assert dist > 20_000_000


def test_spatial_index_empty_and_no_double_reload(tmp_path):
    db = Database(tmp_path / "empty.db")
    db.init_db()

    idx = SpatialIndex(db)
    assert idx.tree is None
    assert idx.plazas == []
    assert idx.last_mtime > 0
    # First check_reload must not reload because load_data sets last_mtime
    assert idx.check_reload() is False
    assert idx.query(40.4168, -3.7038, 1000) == []


def test_spatial_index_loads_verified_only_and_clears_when_empty(tmp_path):
    db = Database(tmp_path / "spots.db")
    db.init_db()
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Madrid", 40.4168, -3.7038, "Ayto. Madrid", "verificada"),
        )
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Comunidad", 40.4169, -3.7039, "Usuario", "pendiente"),
        )

    idx = SpatialIndex(db)
    assert idx.tree is not None
    assert len(idx.plazas) == 1
    hits = idx.query(40.4168, -3.7038, 500)
    assert len(hits) == 1
    assert hits[0]["name"] == "Plaza – Madrid"

    # Reject the only verified spot -> reload must reset tree & plazas to empty
    db.update_plaza_estado(1, "rechazada")
    idx.load_data()
    assert idx.tree is None
    assert idx.plazas == []
    assert idx.query(40.4168, -3.7038, 500) == []


@pytest.mark.asyncio
async def test_spatial_index_async_query_and_reload(tmp_path):
    db = Database(tmp_path / "async.db")
    db.init_db()
    pid = db.add_pending_plaza("Barcelona", 41.3851, 2.1734, "Test")
    idx = SpatialIndex(db, autoload=False)
    await idx.reload_async()
    assert await idx.query_async(41.3851, 2.1734, 500) == []

    db.update_plaza_estado(pid, "verificada")
    await idx.reload_async()
    res = await idx.query_async(41.3851, 2.1734, 500, lang="en")
    assert len(res) == 1
    assert res[0]["name"] == "Spot – Barcelona"


def test_deduplicate_and_cluster_contiguous_spots():
    base_lat, base_lon = 41.3851, 2.1734
    # 4 spots spaced ~4 m apart along latitude (~0.000036 deg ≈ 4 m)
    local = [
        {
            "id": i,
            "name": "Plaza – Barcelona",
            "lat": base_lat + i * 0.000036,
            "lon": base_lon,
            "cat_emoji": "♿",
            "info": "Ayto. Barcelona",
            "source": "local",
            "_dist": 10.0 + i * 4.0,
        }
        for i in range(4)
    ]
    # Add an exact duplicate of spot 0 and a far-away spot (> 25 m)
    local.append(dict(local[0], id=99, _dist=10.5))
    local.append(
        {
            "id": 100,
            "name": "Plaza – Barcelona",
            "lat": base_lat + 0.0003,  # ~33 m away
            "lon": base_lon,
            "cat_emoji": "♿",
            "info": "Ayto. Barcelona",
            "source": "local",
            "_dist": 45.0,
        }
    )
    # Add an OSM spot overlapping spot 0 (< 5 m) and another OSM spot ~8.3 m east of spot 0 (> 5 m from all local spots)
    osm = [
        {
            "id": 500,
            "name": "Plaza (OSM)",
            "lat": base_lat + 0.00001,  # ~1.1 m from spot 0
            "lon": base_lon,
            "cat_emoji": "♿",
            "info": "OpenStreetMap",
            "source": "osm",
            "_dist": 11.0,
        },
        {
            "id": 501,
            "name": "Plaza (OSM)",
            "lat": base_lat,
            "lon": base_lon + 0.00010,  # ~8.3 m east of spot 0, > 5 m from all local spots
            "cat_emoji": "♿",
            "info": "OpenStreetMap",
            "source": "osm",
            "_dist": 18.0,
        },
    ]

    merged = merge_parking(osm, local, max_res=50, cluster_dist_m=15.0)
    assert len(merged) == 2
    assert merged[0]["count"] == 5  # 4 local + 1 non-overlapping OSM within 15 m
    assert merged[0]["name"] == "Plaza – Barcelona"
    assert merged[1]["count"] == 1
    assert merged[1]["id"] == 100


def test_deduplicate_spots_and_cluster_spots_helpers():
    spots = [
        {"lat": 40.0, "lon": -3.0, "_dist": 5.0, "name": "A"},
        {"lat": 40.00002, "lon": -3.0, "_dist": 7.0, "name": "B"},  # ~2.2 m
    ]
    assert len(deduplicate_spots(spots, min_dist_m=5.0)) == 1
    clustered = cluster_spots(spots, max_dist_m=15.0)
    assert len(clustered) == 1
    assert clustered[0]["count"] == 2
    # Inputs must not be mutated
    assert "count" not in spots[0]
