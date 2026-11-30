"""Application entry point, lifecycle hooks, and handler registration."""

from __future__ import annotations

import logging

import httpx
from cachetools import TTLCache
from telegram import BotCommandScopeDefault
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    InlineQueryHandler,
    MessageHandler,
    filters,
)

from diszone.config import CATEGORIES, Settings
from diszone.db import Database
from diszone.handlers.admin import admin_action
from diszone.handlers.commands import (
    cmd_cancel,
    cmd_lang,
    cmd_newparking,
    cmd_start,
    cmd_stats,
    lang_callback,
    make_category_handler,
)
from diszone.handlers.errors import error_handler
from diszone.handlers.inline import inline_query_handler
from diszone.handlers.search import (
    handle_location,
    handle_text,
    map_callback,
    noop_callback,
    pagination_callback,
    update_location_callback,
)
from diszone.i18n import BOT_COMMANDS
from diszone.spatial import SpatialIndex

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def post_init(app: Application) -> None:
    """Initialize DB, non-blocking SpatialIndex, HTTP client, caches, and bot commands."""
    settings: Settings = app.bot_data["settings"]

    db = Database(settings.db_path)
    db.init_db()
    app.bot_data["db"] = db

    spatial_index = SpatialIndex(db, autoload=False)
    await spatial_index.reload_async()
    app.bot_data["spatial_index"] = spatial_index

    app.bot_data["http_client"] = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.http_timeout),
        headers={"User-Agent": settings.user_agent},
    )
    app.bot_data["overpass_cache"] = TTLCache(
        maxsize=settings.overpass_cache_maxsize,
        ttl=settings.overpass_cache_ttl,
    )
    app.bot_data["geocode_cache"] = TTLCache(
        maxsize=settings.geocode_cache_maxsize,
        ttl=settings.geocode_cache_ttl,
    )
    app.bot_data["results_cache"] = TTLCache(
        maxsize=settings.results_cache_maxsize,
        ttl=settings.results_cache_ttl,
    )
    app.bot_data["submission_timestamps"] = {}

    await app.bot.set_my_commands(
        BOT_COMMANDS["es"], scope=BotCommandScopeDefault(), language_code="es"
    )
    await app.bot.set_my_commands(
        BOT_COMMANDS["en"], scope=BotCommandScopeDefault(), language_code="en"
    )
    await app.bot.set_my_commands(BOT_COMMANDS["en"], scope=BotCommandScopeDefault())
    logger.info("Bot inicializado correctamente (DB: %s).", settings.db_path)


async def post_shutdown(app: Application) -> None:
    """Close shared HTTP client gracefully."""
    http_client = app.bot_data.get("http_client")
    if isinstance(http_client, httpx.AsyncClient):
        await http_client.aclose()
    logger.info("Recursos del bot cerrados.")


def build_application(settings: Settings | None = None) -> Application:
    """Construct and configure the Telegram Bot Application."""
    cfg = settings or Settings.from_env()
    if not cfg.telegram_token:
        raise RuntimeError(
            "TELEGRAM_TOKEN no configurado. Define TELEGRAM_TOKEN en .env o entorno."
        )

    app = (
        Application.builder()
        .token(cfg.telegram_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.bot_data["settings"] = cfg

    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("lang", cmd_lang))
    for mode in CATEGORIES:
        app.add_handler(CommandHandler(mode, make_category_handler(mode)))
    app.add_handler(CommandHandler("newparking", cmd_newparking))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("stats", cmd_stats))

    app.add_handler(
        CallbackQueryHandler(admin_action, pattern=r"^admin_(approve|reject)_\d+$")
    )
    app.add_handler(CallbackQueryHandler(lang_callback, pattern=r"^lang_(es|en)$"))
    app.add_handler(
        CallbackQueryHandler(pagination_callback, pattern=r"^page:[^:]+:\d+$")
    )
    app.add_handler(CallbackQueryHandler(map_callback, pattern=r"^map:[^:]+:\d+$"))
    app.add_handler(
        CallbackQueryHandler(update_location_callback, pattern=r"^update_location$")
    )
    app.add_handler(CallbackQueryHandler(noop_callback, pattern=r"^noop$"))

    app.add_handler(
        MessageHandler(
            filters.LOCATION & ~filters.UpdateType.EDITED_MESSAGE, handle_location
        )
    )
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & ~filters.UpdateType.EDITED_MESSAGE,
            handle_text,
        )
    )
    app.add_handler(InlineQueryHandler(inline_query_handler))
    app.add_error_handler(error_handler)
    return app


def main() -> None:
    """Run DisZoneBot polling loop."""
    app = build_application()
    logger.info("Bot iniciado...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
