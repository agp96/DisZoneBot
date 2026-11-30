"""Search, geocoding, location, pagination, and venue map handlers."""

from __future__ import annotations

import asyncio
import html
import logging
import secrets
import sqlite3
import time
from typing import Any

from cachetools import TTLCache
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from diszone.config import CATEGORIES, Settings
from diszone.handlers.rendering import (
    build_location_reply_keyboard,
    build_map_links_keyboard,
    format_spot_title,
    render_search_page,
)
from diszone.i18n import format_radius, get_text, resolve_user_lang
from diszone.services.geocoding import geocode_text
from diszone.services.overpass import query_overpass
from diszone.services.wheelmap import query_wheelmap
from diszone.spatial import merge_parking

logger = logging.getLogger(__name__)


def _get_settings(context: ContextTypes.DEFAULT_TYPE) -> Settings:
    settings = context.bot_data.get("settings")
    return settings if isinstance(settings, Settings) else Settings.from_env(load_env=False)


def _get_results_cache(
    context: ContextTypes.DEFAULT_TYPE, settings: Settings
) -> TTLCache[str, dict[str, Any]]:
    cache = context.bot_data.get("results_cache")
    if cache is None:
        cache = TTLCache(
            maxsize=settings.results_cache_maxsize,
            ttl=settings.results_cache_ttl,
        )
        context.bot_data["results_cache"] = cache
    return cache


def _get_overpass_cache(
    context: ContextTypes.DEFAULT_TYPE, settings: Settings
) -> TTLCache[str, list[dict[str, Any]]]:
    cache = context.bot_data.get("overpass_cache")
    if cache is None:
        cache = TTLCache(
            maxsize=settings.overpass_cache_maxsize,
            ttl=settings.overpass_cache_ttl,
        )
        context.bot_data["overpass_cache"] = cache
    return cache


def _get_geocode_cache(
    context: ContextTypes.DEFAULT_TYPE, settings: Settings
) -> TTLCache[str, dict[str, Any]]:
    cache = context.bot_data.get("geocode_cache")
    if cache is None:
        cache = TTLCache(
            maxsize=settings.geocode_cache_maxsize,
            ttl=settings.geocode_cache_ttl,
        )
        context.bot_data["geocode_cache"] = cache
    return cache


def _check_submission_rate_limit(
    bot_data: dict[str, Any], user_id: int, settings: Settings, now: float
) -> bool:
    """Return True if user is allowed to submit, False if rate-limited."""
    timestamps_map: dict[int, list[float]] = bot_data.setdefault(
        "submission_timestamps", {}
    )
    window_start = now - settings.submission_rate_window_sec
    recent = [ts for ts in timestamps_map.get(user_id, []) if ts >= window_start]
    timestamps_map[user_id] = recent
    return len(recent) < settings.submission_rate_limit


def _record_submission(bot_data: dict[str, Any], user_id: int, now: float) -> None:
    timestamps_map: dict[int, list[float]] = bot_data.setdefault(
        "submission_timestamps", {}
    )
    timestamps_map.setdefault(user_id, []).append(now)


def _load_user_location_and_mode(
    update: Update, context: ContextTypes.DEFAULT_TYPE, db: Any
) -> tuple[str, tuple[float, float] | None, float | None]:
    """Retrieve mode, last_location, and last_location_ts from session or SQLite."""
    mode = context.user_data.get("mode")
    last_loc = context.user_data.get("last_location")
    last_ts = context.user_data.get("last_location_ts")

    user = update.effective_user
    if db is not None and user is not None and (
        mode is None or last_loc is None
    ):
        prefs = db.get_user_prefs(user.id)
        if prefs is not None:
            if mode is None and prefs.get("mode") in CATEGORIES:
                mode = prefs["mode"]
                context.user_data["mode"] = mode
            if last_loc is None and prefs.get("last_location") is not None:
                last_loc = prefs["last_location"]
                last_ts = prefs.get("last_location_ts")
                context.user_data["last_location"] = last_loc
                context.user_data["last_location_ts"] = last_ts

    if mode not in CATEGORIES:
        mode = "parking"
    return mode, last_loc, last_ts


def _save_user_location(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db: Any,
    lat: float,
    lon: float,
    now: float,
) -> None:
    context.user_data["last_location"] = (lat, lon)
    context.user_data["last_location_ts"] = now
    if db is not None and update.effective_user is not None:
        db.upsert_user_prefs(
            update.effective_user.id,
            last_location=(lat, lon),
            last_location_ts=now,
        )


async def execute_search(
    bot_data: dict[str, Any],
    lat: float,
    lon: float,
    mode: str,
    lang: str,
    *,
    settings: Settings,
) -> tuple[list[dict[str, Any]], int]:
    """Run spatial + API search across progressive radii for a given category."""
    http_client = bot_data.get("http_client")
    results: list[dict[str, Any]] = []
    searched_radius = 0

    if mode == "parking":
        spatial_index = bot_data.get("spatial_index")
        overpass_cache = bot_data.get("overpass_cache")
        if overpass_cache is None:
            overpass_cache = TTLCache(
                maxsize=settings.overpass_cache_maxsize,
                ttl=settings.overpass_cache_ttl,
            )
            bot_data["overpass_cache"] = overpass_cache

        for radius in settings.parking_radii:
            searched_radius = radius
            local_task = (
                spatial_index.query_async(lat, lon, radius, lang=lang)
                if spatial_index is not None
                else asyncio.sleep(0, result=[])
            )
            osm_task = (
                query_overpass(
                    lat,
                    lon,
                    radius,
                    client=http_client,
                    cache=overpass_cache,
                    mirrors=settings.overpass_mirrors,
                    user_agent=settings.user_agent,
                    lang=lang,
                )
                if http_client is not None
                else asyncio.sleep(0, result=[])
            )
            local_results, osm_results = await asyncio.gather(local_task, osm_task)
            results = merge_parking(
                osm_results,
                local_results,
                max_res=settings.max_search_results,
                cluster_dist_m=settings.cluster_distance_m,
            )
            if results:
                break
    else:
        wm_cats = CATEGORIES.get(mode, {}).get("wm_cats", [])
        for radius in settings.poi_radii:
            searched_radius = radius
            if http_client is None:
                results = []
            else:
                results = await query_wheelmap(
                    lat,
                    lon,
                    radius,
                    wm_cats,
                    token=settings.wheelmap_token,
                    client=http_client,
                    lang=lang,
                    url=settings.wheelmap_url,
                    user_agent=settings.user_agent,
                )
            if results:
                break

    return results, searched_radius


async def perform_search(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    lat: float,
    lon: float,
    mode: str,
    *,
    is_reuse: bool = False,
    is_stale: bool = False,
    place_name: str | None = None,
    remove_reply_keyboard: bool = False,
) -> None:
    """Execute search, cache paginated results, and render page 0."""
    message = update.effective_message
    if message is None:
        return

    settings = _get_settings(context)
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)
    mode_text = CATEGORIES.get(mode, CATEGORIES["parking"]).get(lang, mode)

    if place_name:
        initial_text = get_text(
            lang,
            "searching_place",
            mode=html.escape(mode_text),
            place=html.escape(place_name),
        )
    elif is_reuse:
        initial_text = get_text(
            lang, "searching_last_loc", mode=html.escape(mode_text)
        )
    else:
        initial_text = get_text(lang, "searching", mode=html.escape(mode_text))

    reply_markup = ReplyKeyboardRemove() if remove_reply_keyboard else None
    msg = await message.reply_text(
        initial_text,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
    )

    results, searched_radius = await execute_search(
        context.bot_data, lat, lon, mode, lang, settings=settings
    )

    if not results:
        await msg.edit_text(
            get_text(
                lang,
                "not_found",
                mode=html.escape(mode_text),
                radius=format_radius(searched_radius),
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    search_id = secrets.token_hex(4)
    radius_label = f"{round(float(results[-1]['_dist']))} m"
    stale_notice = (
        get_text(
            lang,
            "stale_location_notice",
            minutes=max(1, settings.last_location_stale_sec // 60),
        )
        if is_stale
        else None
    )

    results_cache = _get_results_cache(context, settings)
    results_cache[search_id] = {
        "results": results,
        "mode": mode,
        "lang": lang,
        "radius_label": radius_label,
        "place_name": place_name,
        "stale_notice": stale_notice,
        "owner_id": update.effective_user.id if update.effective_user else None,
    }

    text, keyboard = render_search_page(
        results,
        mode,
        lang,
        page=0,
        page_size=settings.page_size,
        search_id=search_id,
        radius_label=radius_label,
        place_name=place_name,
        stale_notice=stale_notice,
    )
    await msg.edit_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )


async def set_search_mode(
    update: Update, context: ContextTypes.DEFAULT_TYPE, mode: str
) -> None:
    """Select category mode, clear pending submission, and reuse last location if present."""
    message = update.effective_message
    if message is None:
        return

    settings = _get_settings(context)
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    context.user_data["esperando_nueva_plaza"] = False
    context.user_data["mode"] = mode

    if db is not None and update.effective_user is not None:
        db.upsert_user_prefs(update.effective_user.id, lang=lang, mode=mode)

    _, last_loc, last_ts = _load_user_location_and_mode(update, context, db)
    if last_loc is not None:
        lat, lon = last_loc
        is_stale = (last_ts is None) or (
            (time.time() - last_ts) > settings.last_location_stale_sec
        )
        await perform_search(
            update,
            context,
            lat,
            lon,
            mode,
            is_reuse=True,
            is_stale=is_stale,
        )
    else:
        mode_text = CATEGORIES.get(mode, CATEGORIES["parking"]).get(lang, mode)
        await message.reply_text(
            get_text(lang, "send_location", mode=html.escape(mode_text)),
            parse_mode=ParseMode.HTML,
            reply_markup=build_location_reply_keyboard(lang),
        )


async def handle_location(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle incoming GPS location for either /newparking or category search."""
    message = update.effective_message
    if message is None or message.location is None:
        return

    settings = _get_settings(context)
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)
    lat = float(message.location.latitude)
    lon = float(message.location.longitude)
    now = time.time()

    if context.user_data.get("esperando_nueva_plaza"):
        context.user_data["esperando_nueva_plaza"] = False
        user_id = update.effective_user.id if update.effective_user else 0

        if not _check_submission_rate_limit(
            context.bot_data, user_id, settings, now
        ):
            await message.reply_text(
                get_text(
                    lang,
                    "new_parking_rate_limited",
                    limit=settings.submission_rate_limit,
                    minutes=max(1, settings.submission_rate_window_sec // 60),
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=ReplyKeyboardRemove(),
            )
            return

        if db is None:
            await message.reply_text(
                get_text(lang, "new_parking_error"),
                parse_mode=ParseMode.HTML,
                reply_markup=ReplyKeyboardRemove(),
            )
            return

        try:
            if db.has_nearby_plaza(
                lat, lon, settings.duplicate_submission_distance_m
            ):
                await message.reply_text(
                    get_text(
                        lang,
                        "new_parking_duplicate",
                        meters=int(settings.duplicate_submission_distance_m),
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_markup=ReplyKeyboardRemove(),
                )
                return

            plaza_id = db.add_pending_plaza(
                "Comunidad", lat, lon, "Aportación de Usuario"
            )
            _record_submission(context.bot_data, user_id, now)

            await message.reply_text(
                get_text(lang, "new_parking_added"),
                parse_mode=ParseMode.HTML,
                reply_markup=ReplyKeyboardRemove(),
            )

            if settings.admin_id:
                keyboard = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                get_text(lang, "admin_approve_btn"),
                                callback_data=f"admin_approve_{plaza_id}",
                            ),
                            InlineKeyboardButton(
                                get_text(lang, "admin_reject_btn"),
                                callback_data=f"admin_reject_{plaza_id}",
                            ),
                        ]
                    ]
                )
                await context.bot.send_message(
                    chat_id=settings.admin_id,
                    text=get_text(
                        lang,
                        "admin_new_spot",
                        plaza_id=plaza_id,
                        lat=f"{lat:.6f}",
                        lon=f"{lon:.6f}",
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                    disable_web_page_preview=True,
                )
        except (sqlite3.Error, TelegramError) as exc:
            logger.error("Error guardando plaza: %s", exc)
            await message.reply_text(
                get_text(lang, "new_parking_error"),
                parse_mode=ParseMode.HTML,
                reply_markup=ReplyKeyboardRemove(),
            )
        return

    _save_user_location(update, context, db, lat, lon, now)
    mode, _, _ = _load_user_location_and_mode(update, context, db)
    await perform_search(
        update,
        context,
        lat,
        lon,
        mode,
        is_reuse=False,
        is_stale=False,
        remove_reply_keyboard=True,
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Geocode free-text addresses/places and trigger search in active category."""
    message = update.effective_message
    if message is None or not message.text:
        return

    query_text = message.text.strip()
    if not query_text:
        return

    settings = _get_settings(context)
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    if context.user_data.get("esperando_nueva_plaza"):
        await message.reply_text(
            get_text(lang, "new_parking_need_gps"),
            parse_mode=ParseMode.HTML,
            reply_markup=build_location_reply_keyboard(lang),
        )
        return

    http_client = context.bot_data.get("http_client")
    geocode_cache = _get_geocode_cache(context, settings)

    geocoded = (
        await geocode_text(
            query_text,
            client=http_client,
            cache=geocode_cache,
            user_agent=settings.user_agent,
            lang=lang,
            photon_url=settings.photon_url,
            nominatim_url=settings.nominatim_url,
        )
        if http_client is not None
        else None
    )

    if geocoded is None:
        await message.reply_text(
            get_text(lang, "geocode_not_found", query=html.escape(query_text)),
            parse_mode=ParseMode.HTML,
        )
        return

    now = time.time()
    lat, lon = float(geocoded["lat"]), float(geocoded["lon"])
    _save_user_location(update, context, db, lat, lon, now)
    mode, _, _ = _load_user_location_and_mode(update, context, db)

    await perform_search(
        update,
        context,
        lat,
        lon,
        mode,
        place_name=str(geocoded.get("display_name") or query_text),
    )


async def pagination_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle bidirectional pagination callbacks using shared renderer."""
    query = update.callback_query
    if query is None:
        return

    settings = _get_settings(context)
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    parts = (query.data or "").split(":")
    if len(parts) != 3:
        await query.answer(get_text(lang, "session_expired"), show_alert=True)
        return

    _, search_id, raw_page = parts
    try:
        page = int(raw_page)
    except ValueError:
        await query.answer(get_text(lang, "session_expired"), show_alert=True)
        return

    results_cache = _get_results_cache(context, settings)
    entry = results_cache.get(search_id)
    if entry is None or not entry.get("results"):
        await query.answer(get_text(lang, "session_expired"), show_alert=True)
        return

    results = entry["results"]
    total_pages = max(1, (len(results) + settings.page_size - 1) // settings.page_size)
    if page < 0 or page >= total_pages:
        await query.answer(get_text(lang, "no_more_results"), show_alert=True)
        return

    await query.answer()
    text, keyboard = render_search_page(
        results,
        entry["mode"],
        entry.get("lang", lang),
        page=page,
        page_size=settings.page_size,
        search_id=search_id,
        radius_label=entry["radius_label"],
        place_name=entry.get("place_name"),
        stale_notice=entry.get("stale_notice"),
    )
    try:
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
            disable_web_page_preview=True,
        )
    except BadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            raise


async def map_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send an interactive Telegram venue pin with Google Maps, Waze, and Apple Maps links."""
    query = update.callback_query
    if query is None:
        return

    settings = _get_settings(context)
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    parts = (query.data or "").split(":")
    if len(parts) != 3:
        await query.answer(get_text(lang, "session_expired"), show_alert=True)
        return

    _, search_id, raw_idx = parts
    try:
        idx = int(raw_idx)
    except ValueError:
        await query.answer(get_text(lang, "session_expired"), show_alert=True)
        return

    results_cache = _get_results_cache(context, settings)
    entry = results_cache.get(search_id)
    if entry is None:
        await query.answer(get_text(lang, "session_expired"), show_alert=True)
        return

    results = entry.get("results", [])
    if not (0 <= idx < len(results)):
        await query.answer(get_text(lang, "no_more_results"), show_alert=True)
        return

    await query.answer()
    place = results[idx]
    entry_lang = entry.get("lang", lang)
    title = format_spot_title(place, entry_lang)
    info = str(place.get("info") or "").strip()
    dist = round(float(place.get("_dist", 0.0)))
    address = f"{info} · ~{dist} m" if info else f"~{dist} m"

    chat_id = (
        query.message.chat_id
        if query.message is not None
        else (update.effective_chat.id if update.effective_chat else None)
    )
    if chat_id is None:
        return

    await context.bot.send_venue(
        chat_id=chat_id,
        latitude=float(place["lat"]),
        longitude=float(place["lon"]),
        title=title,
        address=address,
        reply_markup=build_map_links_keyboard(
            float(place["lat"]), float(place["lon"])
        ),
    )


async def update_location_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Prompt user with a native location button when refreshing stale location."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)
    if query.message is not None:
        await query.message.reply_text(
            get_text(lang, "send_new_location_prompt"),
            parse_mode=ParseMode.HTML,
            reply_markup=build_location_reply_keyboard(lang),
        )


async def noop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Acknowledge informational pagination indicator button."""
    if update.callback_query is not None:
        await update.callback_query.answer()
