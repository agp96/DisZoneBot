"""Global Telegram error handler."""

from __future__ import annotations

import logging

from telegram.ext import ContextTypes

logger = logging.getLogger(__name__)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log unhandled exceptions during update processing."""
    logger.error(
        "Excepción al procesar actualización %s:", update, exc_info=context.error
    )
