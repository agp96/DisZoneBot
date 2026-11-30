"""Tests for Overpass, Wheelmap, and Geocoding services."""

from __future__ import annotations

import httpx
import pytest
from cachetools import TTLCache

from diszone.services.geocoding import geocode_text
from diszone.services.overpass import build_overpass_query, query_overpass
from diszone.services.wheelmap import parse_wheelmap_features, query_wheelmap


@pytest.mark.asyncio
async def test_overpass_query_mirror_fallback_zero_lon_and_cache():
    query_str = build_overpass_query(39.986, 0.0, 500)
    assert 'way["amenity"="parking_space"]["parking_space"="disabled"]' in query_str
    assert 'node["amenity"="parking"]["capacity:disabled"]' in query_str

    calls: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("User-Agent")))
        if "overpass-api.de" in str(request.url):
            return httpx.Response(503, text="Overloaded")
        return httpx.Response(
            200,
            json={
                "elements": [
                    # Meridian 0.0 node (must NOT be discarded!)
                    {"type": "node", "id": 1, "lat": 39.986, "lon": 0.0},
                    # Way with center.lon == 0.0
                    {
                        "type": "way",
                        "id": 2,
                        "center": {"lat": 39.987, "lon": 0.0},
                    },
                    # Invalid element without coords
                    {"type": "node", "id": 3},
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    cache: TTLCache = TTLCache(maxsize=500, ttl=3600)

    async with httpx.AsyncClient(transport=transport) as client:
        res1 = await query_overpass(
            39.986,
            0.0,
            500,
            client=client,
            cache=cache,
            mirrors=(
                "https://overpass-api.de/api/interpreter",
                "https://overpass.kumi.systems/api/interpreter",
            ),
            user_agent="DisZoneBot/1.0",
            lang="es",
        )
        assert len(res1) == 2
        assert res1[0]["lon"] == 0.0
        assert res1[0]["_dist"] == pytest.approx(0.0, abs=1e-6)
        assert all(ua == "DisZoneBot/1.0" for _, ua in calls)
        assert len(calls) == 2

        # Cache must store raw items without _dist
        cached_raw = next(iter(cache.values()))
        assert "_dist" not in cached_raw[0]

        # Second call from a slightly shifted position uses cache and recalculates _dist
        res2 = await query_overpass(
            39.9864,
            0.0002,
            500,
            client=client,
            cache=cache,
            lang="en",
        )
        assert len(calls) == 2  # No additional HTTP calls
        assert len(res2) == 2
        assert res2[0]["_dist"] > 0
        assert res2[0]["name"] == "Spot (OSM)"


def test_wheelmap_defensive_parsing():
    payload = {
        "features": [
            # Valid accessible spot with multilingual dict name and null category
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-3.7038, 40.4168]},
                "properties": {
                    "name": {"en": "Central Cafe", "es": "Café Central"},
                    "category": None,
                    "accessibility": {"accessibleWith": {"wheelchair": True}},
                },
            },
            # Null name, unknown wheelchair -> ⚠️, dict fallback to first language
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-3.7040, 40.4170]},
                "properties": {
                    "name": None,
                    "category": "restaurant",
                    "accessibility": {"accessibleWith": {"wheelchair": None}},
                },
            },
            # Not wheelchair accessible -> filtered out
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [-3.705, 40.418]},
                "properties": {
                    "name": "Stairs Only",
                    "accessibility": {"accessibleWith": {"wheelchair": False}},
                },
            },
            # (0, 0) coordinate -> discarded
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [0, 0]},
                "properties": {"name": "Null Island", "accessibility": {}},
            },
            # Non-Point geometry -> discarded
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": []},
                "properties": {"name": "Polygon Place"},
            },
            # Null geometry -> discarded
            {
                "type": "Feature",
                "geometry": None,
                "properties": {"name": "No Geom"},
            },
        ]
    }

    res_es = parse_wheelmap_features(payload, 40.4168, -3.7038, lang="es")
    assert len(res_es) == 2
    assert res_es[0]["name"] == "Café Central"
    assert res_es[0]["info"] == "Silla de ruedas: ✅"
    assert res_es[1]["name"] == "Desconocido"
    assert res_es[1]["info"] == "Restaurant | Silla de ruedas: ⚠️"
    assert all("❓" not in item["info"] for item in res_es)

    res_en = parse_wheelmap_features(payload, 40.4168, -3.7038, lang="en")
    assert res_en[0]["name"] == "Central Cafe"
    assert res_en[0]["info"] == "Wheelchair: ✅"
    assert res_en[1]["name"] == "Unknown"
    assert res_en[1]["info"] == "Restaurant | Wheelchair: ⚠️"


@pytest.mark.asyncio
async def test_wheelmap_missing_token_returns_empty():
    async with httpx.AsyncClient() as client:
        res = await query_wheelmap(
            40.4, -3.7, 1000, ["restaurant"], token="", client=client
        )
        assert res == []


@pytest.mark.asyncio
async def test_geocoding_photon_and_nominatim_fallback_with_cache():
    requests_seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requests_seen.append((url, request.headers.get("User-Agent")))
        if "photon.komoot.io" in url:
            if "fallback" in url:
                return httpx.Response(200, json={"features": []})
            return httpx.Response(
                200,
                json={
                    "features": [
                        {
                            "geometry": {
                                "type": "Point",
                                "coordinates": [-3.6883, 40.4809],
                            },
                            "properties": {
                                "name": "Hospital Universitario La Paz",
                                "city": "Madrid",
                                "country": "Spain",
                            },
                        }
                    ]
                },
            )
        if "nominatim.openstreetmap.org" in url:
            if "notfound" in url:
                return httpx.Response(200, json=[])
            return httpx.Response(
                200,
                json=[
                    {
                        "lat": "40.4167754",
                        "lon": "-3.7037902",
                        "display_name": "Puerta del Sol, Madrid, España",
                    }
                ],
            )
        return httpx.Response(404)

    cache: TTLCache = TTLCache(maxsize=100, ttl=3600)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        # 1. Photon hit
        r1 = await geocode_text(
            "Hospital La Paz", client=client, cache=cache, lang="es"
        )
        assert r1 is not None
        assert r1["source"] == "photon"
        assert r1["lat"] == pytest.approx(40.4809)
        assert "Hospital Universitario La Paz" in r1["display_name"]

        # Cache hit -> no new HTTP call
        count_before = len(requests_seen)
        r1_cached = await geocode_text(
            "  hospital la paz ", client=client, cache=cache, lang="es"
        )
        assert r1_cached == r1
        assert len(requests_seen) == count_before

        # 2. Photon empty -> Nominatim fallback
        r2 = await geocode_text(
            "fallback Sol Madrid", client=client, cache=cache, lang="es"
        )
        assert r2 is not None
        assert r2["source"] == "nominatim"
        assert "Puerta del Sol" in r2["display_name"]

        # 3. Both empty -> None
        r3 = await geocode_text(
            "fallback notfound xyz", client=client, cache=cache, lang="es"
        )
        assert r3 is None
        assert all(ua == "DisZoneBot/1.0" for _, ua in requests_seen)
