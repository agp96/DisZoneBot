"""Inline mode handler (@DisZoneBot) for searching and sharing from any chat."""

from __future__ import annotations

import logging
from typing import Any

from cachetools import TTLCache
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultsButton,
    InlineQueryResultVenue,
    Update,
)
from telegram.ext import ContextTypes

from diszone.config import CATEGORIES, Settings
from diszone.handlers.rendering import build_google_directions_url, format_spot_title
from diszone.handlers.search import execute_search
from diszone.i18n import get_text, resolve_user_lang
from diszone.services.geocoding import geocode_text

logger = logging.getLogger(__name__)

MAX_INLINE_RESULTS = 15


def parse_inline_query(raw_query: str) -> tuple[str, str]:
    """Parse optional leading category and remaining place text from an inline query."""
    cleaned = (raw_query or "").strip()
    if not cleaned:
        return "parking", ""

    parts = cleaned.split(maxsplit=1)
    first = parts[0].lower()
    if first in CATEGORIES:
        rest = parts[1].strip() if len(parts) > 1 else ""
        return first, rest

    return "parking", cleaned


def build_inline_results(
    results: list[dict[str, Any]],
    mode: str,
    lang: str,
    *,
    limit: int = MAX_INLINE_RESULTS,
) -> list[InlineQueryResultVenue]:
    """Format search results as Telegram InlineQueryResultVenue items."""
    inline_items: list[InlineQueryResultVenue] = []
    directions_label = get_text(lang, "inline_directions")

    for idx, item in enumerate(results[:limit]):
        emoji = str(item.get("cat_emoji", "📌"))
        title = f"{emoji} {format_spot_title(item, lang)}"
        info = str(item.get("info") or "").strip()
        dist = round(float(item.get("_dist", 0.0)))
        address = f"{info} · ~{dist} m" if info else f"~{dist} m"
        lat = float(item["lat"])
        lon = float(item["lon"])

        reply_markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        directions_label,
                        url=build_google_directions_url(lat, lon, mode),
                    )
                ]
            ]
        )
        inline_items.append(
            InlineQueryResultVenue(
                id=f"{mode}:{idx}:{lat:.5f}:{lon:.5f}",
                latitude=lat,
                longitude=lon,
                title=title,
                address=address,
                reply_markup=reply_markup,
            )
        )
    return inline_items


async def inline_query_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle @DisZoneBot inline queries via text geocoding or user GPS location."""
    iq = update.inline_query
    if iq is None:
        return

    settings: Settings = context.bot_data.get("settings") or Settings.from_env(
        load_env=False
    )
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)
    mode, location_text = parse_inline_query(iq.query)

    lat: float | None = None
    lon: float | None = None
    is_personal = False

    if location_text:
        http_client = context.bot_data.get("http_client")
        geocode_cache = context.bot_data.get("geocode_cache")
        if geocode_cache is None:
            geocode_cache = TTLCache(
                maxsize=settings.geocode_cache_maxsize,
                ttl=settings.geocode_cache_ttl,
            )
            context.bot_data["geocode_cache"] = geocode_cache

        if http_client is not None:
            geocoded = await geocode_text(
                location_text,
                client=http_client,
                cache=geocode_cache,
                user_agent=settings.user_agent,
                lang=lang,
                photon_url=settings.photon_url,
                nominatim_url=settings.nominatim_url,
            )
            if geocoded is not None:
                lat = float(geocoded["lat"])
                lon = float(geocoded["lon"])
    elif iq.location is not None:
        lat = float(iq.location.latitude)
        lon = float(iq.location.longitude)
        is_personal = True
    elif db is not None and iq.from_user is not None:
        prefs = db.get_user_prefs(iq.from_user.id)
        if prefs and prefs.get("last_location") is not None:
            lat, lon = prefs["last_location"]
            is_personal = True

    if lat is None or lon is None:
        await iq.answer(
            [],
            cache_time=10,
            is_personal=True,
            button=InlineQueryResultsButton(
                text=get_text(lang, "inline_prompt_btn"),
                start_parameter="start",
            ),
        )
        return

    results, _ = await execute_search(
        context.bot_data, lat, lon, mode, lang, settings=settings
    )
    inline_results = build_inline_results(results, mode, lang)
    await iq.answer(
        inline_results,
        cache_time=60,
        is_personal=is_personal,
    )
