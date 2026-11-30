"""Tests for Telegram handlers, HTML escaping, auth, pagination, geocoding, and inline."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from cachetools import TTLCache
from telegram.constants import ParseMode

from diszone.config import Settings
from diszone.db import Database
from diszone.handlers.admin import admin_action
from diszone.handlers.commands import cmd_lang, cmd_newparking, cmd_stats
from diszone.handlers.inline import (
    build_inline_results,
    inline_query_handler,
    parse_inline_query,
)
from diszone.handlers.rendering import render_search_page
from diszone.handlers.search import (
    handle_location,
    handle_text,
    map_callback,
    pagination_callback,
    set_search_mode,
)
from diszone.spatial import SpatialIndex
from main import build_application


def _make_context(
    *,
    settings: Settings,
    db: Database,
    spatial_index: SpatialIndex | None = None,
    http_client: httpx.AsyncClient | None = None,
    user_data: dict | None = None,
    args: list[str] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        user_data=user_data if user_data is not None else {},
        args=args or [],
        bot_data={
            "settings": settings,
            "db": db,
            "spatial_index": spatial_index,
            "http_client": http_client,
            "overpass_cache": TTLCache(maxsize=100, ttl=3600),
            "geocode_cache": TTLCache(maxsize=100, ttl=3600),
            "results_cache": TTLCache(maxsize=100, ttl=1800),
            "submission_timestamps": {},
        },
        bot=SimpleNamespace(
            send_message=AsyncMock(),
            send_venue=AsyncMock(),
        ),
    )


def test_html_escape_and_travelmode_and_pagination_rendering():
    results = [
        {
            "name": 'Cafe <script> & "Bistro"',
            "lat": 40.4 + i * 0.001,
            "lon": -3.7,
            "cat_emoji": "📌",
            "info": "Restaurant & <Bar>",
            "_dist": 50 + i * 10,
            "count": 3 if i == 0 else 1,
        }
        for i in range(7)
    ]

    text_p0, kb_p0 = render_search_page(
        results,
        mode="food",
        lang="en",
        page=0,
        page_size=5,
        search_id="abc123",
        radius_label="110 m",
    )
    assert "&lt;script&gt; &amp; &quot;Bistro&quot; (3 spots)" in text_p0
    assert "Restaurant &amp; &lt;Bar&gt;" in text_p0

    urls = [
        btn.url
        for row in kb_p0.inline_keyboard
        for btn in row
        if btn.url is not None
    ]
    assert all("travelmode=walking" in u for u in urls)

    callbacks = [
        btn.callback_data
        for row in kb_p0.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "📍 1" in [btn.text for row in kb_p0.inline_keyboard for btn in row]
    assert "page:abc123:1" in callbacks
    assert "noop" in callbacks
    assert "page:abc123:-1" not in callbacks

    _, kb_p1 = render_search_page(
        results,
        mode="parking",
        lang="es",
        page=1,
        page_size=5,
        search_id="abc123",
        radius_label="110 m",
    )
    urls_p1 = [
        btn.url
        for row in kb_p1.inline_keyboard
        for btn in row
        if btn.url is not None
    ]
    assert all("travelmode=driving" in u for u in urls_p1)
    callbacks_p1 = [
        btn.callback_data
        for row in kb_p1.inline_keyboard
        for btn in row
        if btn.callback_data is not None
    ]
    assert "page:abc123:0" in callbacks_p1
    assert "page:abc123:2" not in callbacks_p1


@pytest.mark.asyncio
async def test_admin_action_strict_auth_and_explicit_reload(tmp_path):
    db = Database(tmp_path / "admin.db")
    db.init_db()
    plaza_id = db.add_pending_plaza("Comunidad", 40.4168, -3.7038, "Usuario")
    idx = SpatialIndex(db)
    assert len(idx.plazas) == 0

    settings = Settings(admin_id="999", db_path=tmp_path / "admin.db")

    # 1. Unauthorized user must be rejected without touching DB
    ctx_unauth = _make_context(settings=settings, db=db, spatial_index=idx)
    query_unauth = SimpleNamespace(
        data=f"admin_approve_{plaza_id}",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=SimpleNamespace(text="Pending spot"),
    )
    upd_unauth = SimpleNamespace(
        callback_query=query_unauth,
        effective_user=SimpleNamespace(id=111, language_code="es"),
    )
    await admin_action(upd_unauth, ctx_unauth)
    query_unauth.answer.assert_awaited_once()
    assert query_unauth.answer.call_args.kwargs.get("show_alert") is True
    query_unauth.edit_message_text.assert_not_awaited()
    assert idx.plazas == []

    # 2. Authorized admin approves -> DB updated AND SpatialIndex reloaded explicitly
    ctx_admin = _make_context(settings=settings, db=db, spatial_index=idx)
    query_admin = SimpleNamespace(
        data=f"admin_approve_{plaza_id}",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=SimpleNamespace(text="Pending spot <Madrid>"),
    )
    upd_admin = SimpleNamespace(
        callback_query=query_admin,
        effective_user=SimpleNamespace(id=999, language_code="es"),
    )
    await admin_action(upd_admin, ctx_admin)
    query_admin.answer.assert_awaited_once()
    query_admin.edit_message_text.assert_awaited_once()
    assert (
        query_admin.edit_message_text.call_args.kwargs.get("parse_mode")
        == ParseMode.HTML
    )
    assert "&lt;Madrid&gt;" in query_admin.edit_message_text.call_args.kwargs["text"]
    assert len(idx.plazas) == 1


@pytest.mark.asyncio
async def test_newparking_lang_detection_duplicate_rate_limit_and_clear(tmp_path):
    db = Database(tmp_path / "newp.db")
    db.init_db()
    settings = Settings(
        admin_id="999",
        db_path=tmp_path / "newp.db",
        submission_rate_limit=3,
        submission_rate_window_sec=600,
        duplicate_submission_distance_m=15.0,
    )
    ctx = _make_context(settings=settings, db=db)

    # Trigger /newparking directly (without /start) by an English user
    msg_cmd = SimpleNamespace(reply_text=AsyncMock())
    upd_cmd = SimpleNamespace(
        effective_message=msg_cmd,
        effective_user=SimpleNamespace(id=42, language_code="en-US"),
    )
    await cmd_newparking(upd_cmd, ctx)
    assert ctx.user_data["lang"] == "en"
    assert ctx.user_data["esperando_nueva_plaza"] is True

    # Running another search command clears esperando_nueva_plaza
    msg_food = SimpleNamespace(reply_text=AsyncMock())
    upd_food = SimpleNamespace(
        effective_message=msg_food,
        effective_user=SimpleNamespace(id=42, language_code="en-US"),
    )
    await set_search_mode(upd_food, ctx, "food")
    assert ctx.user_data["esperando_nueva_plaza"] is False

    # Re-enter /newparking and submit 1st spot -> succeeds and notifies admin
    await cmd_newparking(upd_cmd, ctx)
    msg_loc = SimpleNamespace(
        location=SimpleNamespace(latitude=40.4000, longitude=-3.7000),
        reply_text=AsyncMock(),
    )
    upd_loc = SimpleNamespace(
        effective_message=msg_loc,
        effective_user=SimpleNamespace(id=42, language_code="en-US"),
    )
    await handle_location(upd_loc, ctx)
    assert "pending review" in msg_loc.reply_text.call_args.args[0].lower()
    ctx.bot.send_message.assert_awaited_once()

    # Duplicate within <15 m rejected
    await cmd_newparking(upd_cmd, ctx)
    msg_dup = SimpleNamespace(
        location=SimpleNamespace(latitude=40.40002, longitude=-3.7000),
        reply_text=AsyncMock(),
    )
    await handle_location(
        SimpleNamespace(
            effective_message=msg_dup,
            effective_user=SimpleNamespace(id=42, language_code="en-US"),
        ),
        ctx,
    )
    assert "within 15 m" in msg_dup.reply_text.call_args.args[0].lower()

    # Submit 2 more distinct spots (total 3 within 10 min)
    for offset in (0.01, 0.02):
        await cmd_newparking(upd_cmd, ctx)
        msg_ok = SimpleNamespace(
            location=SimpleNamespace(latitude=40.4000 + offset, longitude=-3.7000),
            reply_text=AsyncMock(),
        )
        await handle_location(
            SimpleNamespace(
                effective_message=msg_ok,
                effective_user=SimpleNamespace(id=42, language_code="en-US"),
            ),
            ctx,
        )

    # 4th submission within window is rate-limited
    await cmd_newparking(upd_cmd, ctx)
    msg_rl = SimpleNamespace(
        location=SimpleNamespace(latitude=40.45, longitude=-3.70),
        reply_text=AsyncMock(),
    )
    await handle_location(
        SimpleNamespace(
            effective_message=msg_rl,
            effective_user=SimpleNamespace(id=42, language_code="en-US"),
        ),
        ctx,
    )
    assert "limit" in msg_rl.reply_text.call_args.args[0].lower()


@pytest.mark.asyncio
async def test_pagination_single_answer_and_map_venue(tmp_path):
    db = Database(tmp_path / "page.db")
    db.init_db()
    settings = Settings(db_path=tmp_path / "page.db", page_size=5)
    ctx = _make_context(settings=settings, db=db)

    results = [
        {
            "name": f"Spot {i}",
            "lat": 40.4 + i * 0.0005,
            "lon": -3.7,
            "cat_emoji": "♿",
            "info": "Ayto. Madrid",
            "_dist": 20.0 + i * 10,
            "count": 1,
        }
        for i in range(7)
    ]
    ctx.bot_data["results_cache"]["s1"] = {
        "results": results,
        "mode": "parking",
        "lang": "es",
        "radius_label": "80 m",
        "place_name": None,
        "stale_notice": None,
        "owner_id": 10,
    }

    # Pagination to page 1 calls query.answer ONCE
    q_page = SimpleNamespace(
        data="page:s1:1",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
        message=SimpleNamespace(chat_id=777),
    )
    await pagination_callback(
        SimpleNamespace(
            callback_query=q_page,
            effective_user=SimpleNamespace(id=10, language_code="es"),
        ),
        ctx,
    )
    assert q_page.answer.await_count == 1
    assert "Spot 6" in q_page.edit_message_text.call_args.args[0]

    # Expired session answers ONCE with alert
    q_exp = SimpleNamespace(
        data="page:missing:1",
        answer=AsyncMock(),
        edit_message_text=AsyncMock(),
    )
    await pagination_callback(
        SimpleNamespace(
            callback_query=q_exp,
            effective_user=SimpleNamespace(id=10, language_code="es"),
        ),
        ctx,
    )
    assert q_exp.answer.await_count == 1
    assert q_exp.answer.call_args.kwargs["show_alert"] is True

    # Map pin button sends venue + Google Maps, Waze, Apple Maps
    q_map = SimpleNamespace(
        data="map:s1:0",
        answer=AsyncMock(),
        message=SimpleNamespace(chat_id=777),
    )
    await map_callback(
        SimpleNamespace(
            callback_query=q_map,
            effective_user=SimpleNamespace(id=10, language_code="es"),
            effective_chat=SimpleNamespace(id=777),
        ),
        ctx,
    )
    assert q_map.answer.await_count == 1
    ctx.bot.send_venue.assert_awaited_once()
    venue_kwargs = ctx.bot.send_venue.call_args.kwargs
    assert venue_kwargs["title"] == "Spot 0"
    nav_urls = [
        b.url for b in venue_kwargs["reply_markup"].inline_keyboard[0]
    ]
    assert any("google.com/maps" in u for u in nav_urls)
    assert any("waze.com/ul?ll=" in u and "navigate=yes" in u for u in nav_urls)
    assert any("maps.apple.com/?daddr=" in u for u in nav_urls)


@pytest.mark.asyncio
async def test_text_geocoding_stale_location_lang_and_stats(tmp_path):
    db = Database(tmp_path / "text.db")
    db.init_db()
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Madrid", 40.4809, -3.6883, "Ayto. Madrid", "verificada"),
        )
    idx = SpatialIndex(db)
    settings = Settings(
        admin_id="999",
        wheelmap_token="",
        db_path=tmp_path / "text.db",
        last_location_stale_sec=1800,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if "photon.komoot.io" in str(request.url):
            if "unknownplace" in str(request.url):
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
                                "name": "Hospital La Paz",
                                "city": "Madrid",
                            },
                        }
                    ]
                },
            )
        if "nominatim" in str(request.url):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={"elements": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        ctx = _make_context(
            settings=settings, db=db, spatial_index=idx, http_client=client
        )

        # Text search triggers geocoding + search
        status_msg = SimpleNamespace(edit_text=AsyncMock())
        msg = SimpleNamespace(
            text="Hospital La Paz",
            reply_text=AsyncMock(return_value=status_msg),
        )
        await handle_text(
            SimpleNamespace(
                effective_message=msg,
                effective_user=SimpleNamespace(id=55, language_code="es"),
            ),
            ctx,
        )
        assert ctx.user_data["last_location"] == pytest.approx((40.4809, -3.6883))
        assert "Hospital La Paz, Madrid" in status_msg.edit_text.call_args.args[0]

        # Unknown place shows helpful message with /help
        msg_bad = SimpleNamespace(text="unknownplace", reply_text=AsyncMock())
        await handle_text(
            SimpleNamespace(
                effective_message=msg_bad,
                effective_user=SimpleNamespace(id=55, language_code="es"),
            ),
            ctx,
        )
        assert "/help" in msg_bad.reply_text.call_args.args[0]

        # Stale location (>30 min) shows notice and update button
        ctx.user_data["last_location_ts"] = time.time() - 3600
        status_stale = SimpleNamespace(edit_text=AsyncMock())
        msg_stale = SimpleNamespace(reply_text=AsyncMock(return_value=status_stale))
        await set_search_mode(
            SimpleNamespace(
                effective_message=msg_stale,
                effective_user=SimpleNamespace(id=55, language_code="es"),
            ),
            ctx,
            "parking",
        )
        edited_text = status_stale.edit_text.call_args.args[0]
        assert "30 min" in edited_text
        cb_data = [
            b.callback_data
            for row in status_stale.edit_text.call_args.kwargs["reply_markup"].inline_keyboard
            for b in row
            if b.callback_data
        ]
        assert "update_location" in cb_data

        # /lang en updates preference
        msg_lang = SimpleNamespace(reply_text=AsyncMock())
        ctx.args = ["en"]
        await cmd_lang(
            SimpleNamespace(
                effective_message=msg_lang,
                effective_user=SimpleNamespace(id=55, language_code="es"),
            ),
            ctx,
        )
        assert ctx.user_data["lang"] == "en"
        assert db.get_user_prefs(55)["lang"] == "en"

        # /stats shows real WHEELMAP_TOKEN status (Not configured)
        msg_stats = SimpleNamespace(reply_text=AsyncMock())
        await cmd_stats(
            SimpleNamespace(
                effective_message=msg_stats,
                effective_user=SimpleNamespace(id=999, language_code="en"),
            ),
            ctx,
        )
        assert "Not configured" in msg_stats.reply_text.call_args.args[0]


def test_inline_query_parsing_and_venue_formatting():
    assert parse_inline_query("parking Hospital La Paz") == ("parking", "Hospital La Paz")
    assert parse_inline_query("food Sol Madrid") == ("food", "Sol Madrid")
    assert parse_inline_query("Sol Madrid") == ("parking", "Sol Madrid")
    assert parse_inline_query("toilets") == ("toilets", "")
    assert parse_inline_query("") == ("parking", "")

    venues = build_inline_results(
        [
            {
                "name": "Plaza – Madrid",
                "lat": 40.4168,
                "lon": -3.7038,
                "cat_emoji": "♿",
                "info": "Ayto. Madrid",
                "_dist": 42.0,
                "count": 2,
            }
        ],
        mode="parking",
        lang="es",
    )
    assert len(venues) == 1
    assert venues[0].title == "♿ Plaza – Madrid (2 plazas)"
    assert "Ayto. Madrid" in venues[0].address
    assert "~42 m" in venues[0].address
    assert (
        "travelmode=driving"
        in venues[0].reply_markup.inline_keyboard[0][0].url
    )


@pytest.mark.asyncio
async def test_inline_query_handler_with_location(tmp_path):
    db = Database(tmp_path / "inline.db")
    db.init_db()
    with db.get_connection() as conn:
        conn.execute(
            "INSERT INTO plazas (ciudad, lat, lon, fuente, estado) VALUES (?, ?, ?, ?, ?)",
            ("Madrid", 40.4168, -3.7038, "Ayto. Madrid", "verificada"),
        )
    idx = SpatialIndex(db)
    settings = Settings(db_path=tmp_path / "inline.db")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"elements": []})
        )
    ) as client:
        ctx = _make_context(
            settings=settings, db=db, spatial_index=idx, http_client=client
        )
        iq = SimpleNamespace(
            query="parking",
            location=SimpleNamespace(latitude=40.4168, longitude=-3.7038),
            from_user=SimpleNamespace(id=77, language_code="en"),
            answer=AsyncMock(),
        )
        await inline_query_handler(
            SimpleNamespace(inline_query=iq, effective_user=iq.from_user), ctx
        )
        iq.answer.assert_awaited_once()
        results = iq.answer.call_args.args[0]
        assert len(results) == 1
        assert "Spot – Madrid" in results[0].title


@pytest.mark.asyncio
async def test_live_location_guard_and_app_registration(tmp_path):
    settings = Settings(telegram_token="123:ABC", db_path=tmp_path / "app.db")
    app = build_application(settings)
    # Check all 5 category handlers plus start/help/lang/newparking/cancel/stats
    commands = {
        cmd
        for handler in app.handlers[0]
        if hasattr(handler, "commands")
        for cmd in handler.commands
    }
    assert {"start", "help", "lang", "parking", "food", "toilets", "shopping", "leisure", "newparking", "cancel", "stats"} <= commands

    # handle_location with effective_message=None must not crash
    db = Database(tmp_path / "app.db")
    db.init_db()
    ctx = _make_context(settings=settings, db=db)
    await handle_location(
        SimpleNamespace(effective_message=None, effective_user=None), ctx
    )
