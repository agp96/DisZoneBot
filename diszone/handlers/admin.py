"""Admin moderation callbacks."""

from __future__ import annotations

import html
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from diszone.config import Settings
from diszone.i18n import get_text, resolve_user_lang

logger = logging.getLogger(__name__)


async def admin_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Approve or reject a community-submitted parking spot after strict ADMIN_ID check."""
    query = update.callback_query
    if query is None:
        return

    settings: Settings = context.bot_data.get("settings") or Settings.from_env(
        load_env=False
    )
    db = context.bot_data.get("db")
    lang = resolve_user_lang(update, context, db)

    user = update.effective_user
    if (
        not settings.admin_id
        or user is None
        or str(user.id) != str(settings.admin_id)
    ):
        await query.answer(get_text(lang, "unauthorized"), show_alert=True)
        return

    parts = (query.data or "").split("_")
    if len(parts) != 3 or parts[1] not in {"approve", "reject"}:
        await query.answer(get_text(lang, "no_more_results"), show_alert=True)
        return

    action = parts[1]
    try:
        plaza_id = int(parts[2])
    except ValueError:
        await query.answer(get_text(lang, "no_more_results"), show_alert=True)
        return

    if db is None:
        await query.answer(get_text(lang, "stats_error"), show_alert=True)
        return

    new_status = "verificada" if action == "approve" else "rechazada"
    db.update_plaza_estado(plaza_id, new_status)

    if action == "approve":
        spatial_index = context.bot_data.get("spatial_index")
        if spatial_index is not None:
            await spatial_index.reload_async()
        status_text = get_text(lang, "admin_approved_status", plaza_id=plaza_id)
    else:
        status_text = get_text(lang, "admin_rejected_status", plaza_id=plaza_id)

    await query.answer()
    base_text = html.escape((query.message.text if query.message else "") or "")
    await query.edit_message_text(
        text=f"{base_text}\n\n<b>{html.escape(status_text)}</b>",
        parse_mode=ParseMode.HTML,
    )
