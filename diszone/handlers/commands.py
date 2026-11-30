"""Command handlers (/start, /help, /lang, /newparking, /cancel, /stats, categories)."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Coroutine
from typing import Any

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from diszone.config import Settings
from diszone.handlers.rendering import build_location_reply_keyboard
from diszone.handlers.search import set_search_mode
from diszone.i18n import SUPPORTED_LANGUAGES, get_text, resolve_user_lang

logger = logging.getLogger(__name__)


def make_category_handler(
    mode: str,
) -> Callable[[Update, ContextTypes.DEFAULT_TYPE], Coroutine[Any, Any, None]]:
    """Dynamically build a command handler for a search category."""

    async def category_handler(
        update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        await set_search_mode(update, context, mode)

    category_handler.__name__ = f"cmd_{mode}"
    return category_handler


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show localized help text and clear any pending submission state."""
    message = update.effective_message
    if message is None:
        return
    context.user_data["esperando_nueva_plaza"] = False
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)
    await message.reply_text(
        get_text(lang, "help"),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def cmd_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Allow switching user interface language via /lang [es|en] or buttons."""
    message = update.effective_message
    if message is None:
        return
    context.user_data["esperando_nueva_plaza"] = False
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    if context.args:
        requested = context.args[0].strip().lower()
        if requested in SUPPORTED_LANGUAGES:
            context.user_data["lang"] = requested
            if db is not None and update.effective_user is not None:
                db.upsert_user_prefs(update.effective_user.id, lang=requested)
            await message.reply_text(
                get_text(requested, "language_updated"),
                parse_mode=ParseMode.HTML,
            )
            return
        await message.reply_text(
            get_text(lang, "language_invalid"),
            parse_mode=ParseMode.HTML,
        )
        return

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🇪🇸 Español", callback_data="lang_es"),
                InlineKeyboardButton("🇬🇧 English", callback_data="lang_en"),
            ]
        ]
    )
    await message.reply_text(
        get_text(lang, "choose_language"),
        parse_mode=ParseMode.HTML,
        reply_markup=keyboard,
    )


async def lang_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Persist selected language from inline /lang keyboard."""
    query = update.callback_query
    if query is None:
        return
    await query.answer()

    selected = (query.data or "").removeprefix("lang_")
    if selected not in SUPPORTED_LANGUAGES:
        return

    context.user_data["lang"] = selected
    db = context.bot_data.get("db")
    if db is not None and update.effective_user is not None:
        db.upsert_user_prefs(update.effective_user.id, lang=selected)

    await query.edit_message_text(
        get_text(selected, "language_updated"),
        parse_mode=ParseMode.HTML,
    )


async def cmd_newparking(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Prompt user to share GPS location for a new community PMR spot."""
    message = update.effective_message
    if message is None:
        return
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)
    context.user_data["esperando_nueva_plaza"] = True
    await message.reply_text(
        get_text(lang, "new_parking"),
        parse_mode=ParseMode.HTML,
        reply_markup=build_location_reply_keyboard(lang),
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cancel active /newparking submission workflow."""
    message = update.effective_message
    if message is None:
        return
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    if context.user_data.get("esperando_nueva_plaza"):
        context.user_data["esperando_nueva_plaza"] = False
        await message.reply_text(
            get_text(lang, "cancelled"),
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardRemove(),
        )
    else:
        await message.reply_text(
            get_text(lang, "nothing_to_cancel"),
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardRemove(),
        )


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display bot statistics to the configured administrator."""
    message = update.effective_message
    if message is None:
        return

    settings: Settings = context.bot_data.get("settings") or Settings.from_env(
        load_env=False
    )
    user = update.effective_user
    if (
        not settings.admin_id
        or user is None
        or str(user.id) != str(settings.admin_id)
    ):
        return

    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    try:
        stats = db.get_stats() if db is not None else {"verified": 0, "pending": 0, "cities": 0}
        spatial_index = context.bot_data.get("spatial_index")
        loaded_count = len(spatial_index.plazas) if spatial_index is not None else 0
        kdtree_line = (
            get_text(lang, "stats_kdtree", count=loaded_count)
            if spatial_index is not None and spatial_index.tree is not None
            else get_text(lang, "stats_kdtree_empty")
        )
        wheelmap_status = (
            get_text(lang, "stats_configured")
            if settings.wheelmap_token
            else get_text(lang, "stats_not_configured")
        )

        lines = [
            get_text(lang, "stats_title"),
            "",
            get_text(lang, "stats_verified", count=stats["verified"]),
            get_text(lang, "stats_pending", count=stats["pending"]),
            get_text(lang, "stats_cities", count=stats["cities"]),
            "",
            kdtree_line,
            get_text(lang, "stats_wheelmap", status=wheelmap_status),
            get_text(lang, "stats_overpass", count=len(settings.overpass_mirrors)),
        ]
        await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    except (sqlite3.Error, KeyError, TypeError, ValueError) as exc:
        logger.error("Error en /stats: %s", exc)
        await message.reply_text(
            get_text(lang, "stats_error"),
            parse_mode=ParseMode.HTML,
        )
