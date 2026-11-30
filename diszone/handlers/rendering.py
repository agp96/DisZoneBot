"""HTML rendering and inline/reply keyboard builders for search results."""

from __future__ import annotations

import html
import math
from typing import Any

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from diszone.config import CATEGORIES
from diszone.i18n import get_text


def build_google_directions_url(lat: float, lon: float, mode: str) -> str:
    """Build a Google Maps directions URL with category-appropriate travelmode."""
    travelmode = CATEGORIES.get(mode, {}).get("travelmode", "driving")
    return (
        "https://www.google.com/maps/dir/?api=1"
        f"&destination={lat},{lon}&travelmode={travelmode}"
    )


def build_map_links_keyboard(lat: float, lon: float) -> InlineKeyboardMarkup:
    """Build multi-navigator links (Google Maps, Waze, Apple Maps)."""
    buttons = [
        [
            InlineKeyboardButton(
                "Google Maps",
                url=f"https://www.google.com/maps/search/?api=1&query={lat},{lon}",
            ),
            InlineKeyboardButton(
                "Waze",
                url=f"https://waze.com/ul?ll={lat},{lon}&navigate=yes",
            ),
            InlineKeyboardButton(
                "Apple Maps",
                url=f"https://maps.apple.com/?daddr={lat},{lon}",
            ),
        ]
    ]
    return InlineKeyboardMarkup(buttons)


def build_location_reply_keyboard(lang: str) -> ReplyKeyboardMarkup:
    """Build native Telegram location-sharing reply keyboard."""
    return ReplyKeyboardMarkup(
        [[KeyboardButton(get_text(lang, "share_location_btn"), request_location=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def format_spot_title(place: dict[str, Any], lang: str) -> str:
    """Build plain-text title including cluster spot count when > 1."""
    name = str(place.get("name") or get_text(lang, "unknown_place"))
    count = int(place.get("count", 1) or 1)
    if count > 1:
        count_label = get_text(lang, "spots_count", count=count)
        return f"{name} ({count_label})"
    return name


def format_result(place: dict[str, Any], idx: int, lang: str) -> str:
    """Format a single result card safely in HTML."""
    emoji = html.escape(str(place.get("cat_emoji", "📌")))
    title = html.escape(format_spot_title(place, lang))
    info = str(place.get("info") or "").strip()
    dist = round(float(place.get("_dist", 0.0)))

    lines = [f"{emoji} <b>{idx}. {title}</b>"]
    if info:
        lines.append(f"ℹ️ {html.escape(info)}")
    lines.append(get_text(lang, "distance", dist=dist))
    return "\n".join(lines)


def _truncate_button_label(text: str, max_len: int = 34) -> str:
    if len(text) <= max_len:
        return text
    return f"{text[: max_len - 1].rstrip()}…"


def render_search_page(
    results: list[dict[str, Any]],
    mode: str,
    lang: str,
    page: int,
    page_size: int,
    search_id: str,
    radius_label: str,
    *,
    place_name: str | None = None,
    stale_notice: str | None = None,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render paginated search results and inline navigation controls."""
    total_pages = max(1, math.ceil(len(results) / page_size))
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * page_size
    page_items = results[start : start + page_size]

    mode_text = CATEGORIES.get(mode, CATEGORIES["parking"]).get(lang, mode)
    header_parts: list[str] = []
    if place_name:
        header_parts.append(
            get_text(lang, "found_place_prefix", place=html.escape(place_name)).rstrip()
        )
    header_parts.append(
        get_text(
            lang,
            "found",
            n=len(results),
            mode=html.escape(mode_text),
            radio=html.escape(radius_label),
        )
    )
    if stale_notice:
        header_parts.append(stale_notice)

    cards = [
        format_result(item, start + offset + 1, lang)
        for offset, item in enumerate(page_items)
    ]
    text = "\n".join(header_parts) + "\n\n" + "\n\n".join(cards)

    keyboard: list[list[InlineKeyboardButton]] = []
    for offset, item in enumerate(page_items):
        abs_idx = start + offset + 1
        short_name = _truncate_button_label(format_spot_title(item, lang))
        keyboard.append(
            [
                InlineKeyboardButton(
                    get_text(lang, "directions", idx=abs_idx, name=short_name),
                    url=build_google_directions_url(item["lat"], item["lon"], mode),
                )
            ]
        )

    # Compact map pin row for current page
    if page_items:
        keyboard.append(
            [
                InlineKeyboardButton(
                    f"📍 {start + offset + 1}",
                    callback_data=f"map:{search_id}:{start + offset}",
                )
                for offset, _ in enumerate(page_items)
            ]
        )

    # Bidirectional pagination row
    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav_row.append(
                InlineKeyboardButton(
                    get_text(lang, "prev_page"),
                    callback_data=f"page:{search_id}:{safe_page - 1}",
                )
            )
        nav_row.append(
            InlineKeyboardButton(
                get_text(
                    lang,
                    "page_indicator",
                    page=safe_page + 1,
                    total=total_pages,
                ),
                callback_data="noop",
            )
        )
        if safe_page + 1 < total_pages:
            nav_row.append(
                InlineKeyboardButton(
                    get_text(lang, "next_page"),
                    callback_data=f"page:{search_id}:{safe_page + 1}",
                )
            )
        keyboard.append(nav_row)

    if stale_notice:
        keyboard.append(
            [
                InlineKeyboardButton(
                    get_text(lang, "update_location_btn"),
                    callback_data="update_location",
                )
            ]
        )

    return text, InlineKeyboardMarkup(keyboard)
