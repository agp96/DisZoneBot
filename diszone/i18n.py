"""Internationalization (i18n) and language detection helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from telegram import BotCommand

if TYPE_CHECKING:
    from telegram import Update
    from telegram.ext import ContextTypes

    from diszone.db import Database

SUPPORTED_LANGUAGES: tuple[str, ...] = ("es", "en")

TEXTS: dict[str, dict[str, str]] = {
    "es": {
        "searching": "🔍 Buscando {mode} cercanos...",
        "searching_last_loc": "🔍 Buscando {mode} con tu última ubicación...",
        "searching_place": "🔍 Buscando {mode} cerca de <b>{place}</b>...",
        "stale_location_notice": (
            "⏱️ <i>Reutilizando tu última ubicación guardada (hace más de {minutes} min). "
            "Pulsa «Actualizar ubicación» o escribe una dirección para cambiarla.</i>"
        ),
        "not_found": (
            "😞 No encontré {mode} en un radio de {radius}.\n\n"
            "Puede que no estén mapeados aún."
        ),
        "found": "♿ <b>{n} {mode} encontrado(s)</b> (radio {radio})",
        "found_place_prefix": "📍 <b>{place}</b>\n",
        "directions": "🧭 {idx}. {name}",
        "inline_directions": "🧭 Cómo llegar",
        "prev_page": "⬅️ Anterior",
        "next_page": "Siguiente ➡️",
        "page_indicator": "Página {page}/{total}",
        "spots_count": "{count} plazas",
        "wheelchair_label": "Silla de ruedas",
        "unknown_place": "Desconocido",
        "osm_spot_name": "Plaza (OSM)",
        "local_spot_name": "Plaza – {ciudad}",
        "send_location": (
            "📍 Envíame tu <b>ubicación</b> para buscar {mode}.\n"
            "Pulsa el botón de abajo o escribe una dirección / lugar (ej: <i>Sol, Madrid</i>)."
        ),
        "share_location_btn": "📍 Enviar mi ubicación",
        "update_location_btn": "📍 Actualizar ubicación",
        "send_new_location_prompt": "📍 Pulsa el botón de abajo para compartir tu ubicación actual:",
        "new_parking": (
            "📍 Envía la ubicación exacta de la nueva plaza y la añadiremos. "
            "(Usa /cancel para abortar)"
        ),
        "new_parking_added": (
            "✅ Plaza enviada y pendiente de revisión. ¡Gracias por tu aportación!"
        ),
        "new_parking_rate_limited": (
            "⏳ Has alcanzado el límite de aportaciones recientes "
            "(máx. {limit} cada {minutes} min). Inténtalo más tarde."
        ),
        "new_parking_duplicate": (
            "ℹ️ Ya existe una plaza registrada a menos de {meters} m de esa ubicación. "
            "¡Gracias igualmente!"
        ),
        "new_parking_error": "❌ Error interno al guardar la plaza.",
        "new_parking_need_gps": (
            "📍 Para añadir una plaza necesito tu pin GPS exacto. "
            "Usa el botón de ubicación o /cancel para cancelar."
        ),
        "help": (
            "♿ <b>DisZoneBot</b> - Radar de Accesibilidad\n\n"
            "Comandos disponibles:\n"
            "/parking - ♿ Plazas de Aparcamiento PMR\n"
            "/newparking - 📍 Añadir nueva plaza PMR al mapa\n"
            "/food - 🍽️ Restaurantes y Bares\n"
            "/toilets - 🚻 Baños Públicos\n"
            "/shopping - 🛒 Supermercados y Tiendas\n"
            "/leisure - 🏛️ Ocio y Cultura\n"
            "/lang - 🌐 Cambiar idioma\n"
            "/cancel - 🚫 Cancelar operación\n\n"
            "💡 También puedes enviarme directamente una dirección o lugar por texto "
            "(ej: <i>Hospital La Paz, Madrid</i>) o usarme en cualquier chat con <code>@DisZoneBot</code>."
        ),
        "cancelled": "🚫 Operación cancelada. Elige una categoría (ej: /parking) y envía tu ubicación.",
        "nothing_to_cancel": "👍 No había ninguna operación pendiente.",
        "distance": "📏 Distancia: ~{dist} m",
        "no_more_results": "No hay más resultados.",
        "session_expired": "⏳ Esta búsqueda ha expirado. Realiza una nueva búsqueda.",
        "unauthorized": "⛔ No tienes permisos para realizar esta acción.",
        "geocode_not_found": (
            "🔎 No encontré la dirección o lugar <b>{query}</b>.\n\n"
            "Prueba a ser más específico, envía tu ubicación GPS o consulta /help."
        ),
        "choose_language": "🌐 Elige tu idioma / Choose your language:",
        "language_updated": "✅ Idioma configurado en Español 🇪🇸",
        "language_invalid": "Uso: /lang es | /lang en",
        "stats_error": "❌ Error al obtener estadísticas.",
        "stats_configured": "Configurada ✅",
        "stats_not_configured": "No configurada ⚠️",
        "stats_title": "📊 <b>Panel de Administración - DisZoneBot</b>",
        "stats_verified": "♿ <b>Plazas Verificadas (KDTree):</b> {count}",
        "stats_pending": "⏳ <b>Aportaciones Pendientes:</b> {count}",
        "stats_cities": "🏙️ <b>Ciudades o Fuentes distintas:</b> {count}",
        "stats_kdtree": "🌲 <b>Estado KDTree:</b> Activo (Cargadas {count} coordenadas)",
        "stats_kdtree_empty": "🌲 <b>Estado KDTree:</b> Vacío (0 coordenadas)",
        "stats_wheelmap": "☁️ <b>Wheelmap API:</b> {status}",
        "stats_overpass": "🌍 <b>Overpass API:</b> {count} espejos configurados",
        "admin_new_spot": (
            "🆕 <b>Nueva plaza reportada por la comunidad</b>\n"
            "🆔 ID: <code>{plaza_id}</code>\n"
            "📍 Lat: <code>{lat}</code> | Lon: <code>{lon}</code>\n"
            "🔗 <a href=\"https://www.google.com/maps?q={lat},{lon}\">Ver en Google Maps</a>"
        ),
        "admin_approve_btn": "✅ Aprobar",
        "admin_reject_btn": "❌ Rechazar",
        "admin_approved_status": "✅ Plaza {plaza_id} aprobada y añadida al mapa.",
        "admin_rejected_status": "❌ Plaza {plaza_id} rechazada.",
        "inline_prompt_btn": "Buscar o enviar ubicación",
    },
    "en": {
        "searching": "🔍 Searching for nearby {mode}...",
        "searching_last_loc": "🔍 Searching for nearby {mode} using your last location...",
        "searching_place": "🔍 Searching for {mode} near <b>{place}</b>...",
        "stale_location_notice": (
            "⏱️ <i>Reusing your saved location (over {minutes} min old). "
            "Tap «Update location» or type an address to change it.</i>"
        ),
        "not_found": (
            "😞 No {mode} found within {radius}.\n\n"
            "They may not be mapped yet."
        ),
        "found": "♿ <b>{n} {mode} found</b> (radius {radio})",
        "found_place_prefix": "📍 <b>{place}</b>\n",
        "directions": "🧭 {idx}. {name}",
        "inline_directions": "🧭 Directions",
        "prev_page": "⬅️ Previous",
        "next_page": "Next ➡️",
        "page_indicator": "Page {page}/{total}",
        "spots_count": "{count} spots",
        "wheelchair_label": "Wheelchair",
        "unknown_place": "Unknown",
        "osm_spot_name": "Spot (OSM)",
        "local_spot_name": "Spot – {ciudad}",
        "send_location": (
            "📍 Send me your <b>location</b> to find {mode}.\n"
            "Tap the button below or type an address / place (e.g., <i>Sol, Madrid</i>)."
        ),
        "share_location_btn": "📍 Share my location",
        "update_location_btn": "📍 Update location",
        "send_new_location_prompt": "📍 Tap the button below to share your current location:",
        "new_parking": (
            "📍 Send the exact location of the new parking spot and we'll add it. "
            "(Use /cancel to abort)"
        ),
        "new_parking_added": (
            "✅ Parking spot submitted and pending review. Thank you for your contribution!"
        ),
        "new_parking_rate_limited": (
            "⏳ You have reached the recent submission limit "
            "(max {limit} every {minutes} min). Please try again later."
        ),
        "new_parking_duplicate": (
            "ℹ️ A parking spot is already registered within {meters} m of that location. "
            "Thank you anyway!"
        ),
        "new_parking_error": "❌ Internal error while saving the parking spot.",
        "new_parking_need_gps": (
            "📍 To add a parking spot, please send an exact GPS location pin "
            "using the button below or /cancel to abort."
        ),
        "help": (
            "♿ <b>DisZoneBot</b> - Accessibility Radar\n\n"
            "Available commands:\n"
            "/parking - ♿ Disabled Parking Spots\n"
            "/newparking - 📍 Add a new PMR spot to the map\n"
            "/food - 🍽️ Accessible Restaurants & Bars\n"
            "/toilets - 🚻 Accessible Public Toilets\n"
            "/shopping - 🛒 Accessible Supermarkets & Shops\n"
            "/leisure - 🏛️ Accessible Leisure & Culture\n"
            "/lang - 🌐 Change language\n"
            "/cancel - 🚫 Cancel operation\n\n"
            "💡 You can also type an address or place name directly "
            "(e.g., <i>Times Square, New York</i>) or use me inline in any chat via <code>@DisZoneBot</code>."
        ),
        "cancelled": "🚫 Operation cancelled. Choose a category (e.g., /parking) and send your location.",
        "nothing_to_cancel": "👍 Nothing to cancel.",
        "distance": "📏 Distance: ~{dist} m",
        "no_more_results": "No more results.",
        "session_expired": "⏳ This search has expired. Please run a new search.",
        "unauthorized": "⛔ You are not authorized to perform this action.",
        "geocode_not_found": (
            "🔎 I couldn't find the address or place <b>{query}</b>.\n\n"
            "Try being more specific, send your GPS location, or check /help."
        ),
        "choose_language": "🌐 Elige tu idioma / Choose your language:",
        "language_updated": "✅ Language set to English 🇬🇧",
        "language_invalid": "Usage: /lang es | /lang en",
        "stats_error": "❌ Error retrieving statistics.",
        "stats_configured": "Configured ✅",
        "stats_not_configured": "Not configured ⚠️",
        "stats_title": "📊 <b>Admin Panel - DisZoneBot</b>",
        "stats_verified": "♿ <b>Verified Spots (KDTree):</b> {count}",
        "stats_pending": "⏳ <b>Pending Submissions:</b> {count}",
        "stats_cities": "🏙️ <b>Distinct Cities or Sources:</b> {count}",
        "stats_kdtree": "🌲 <b>KDTree Status:</b> Active ({count} coordinates loaded)",
        "stats_kdtree_empty": "🌲 <b>KDTree Status:</b> Empty (0 coordinates)",
        "stats_wheelmap": "☁️ <b>Wheelmap API:</b> {status}",
        "stats_overpass": "🌍 <b>Overpass API:</b> {count} mirrors configured",
        "admin_new_spot": (
            "🆕 <b>New community parking spot reported</b>\n"
            "🆔 ID: <code>{plaza_id}</code>\n"
            "📍 Lat: <code>{lat}</code> | Lon: <code>{lon}</code>\n"
            "🔗 <a href=\"https://www.google.com/maps?q={lat},{lon}\">View on Google Maps</a>"
        ),
        "admin_approve_btn": "✅ Approve",
        "admin_reject_btn": "❌ Reject",
        "admin_approved_status": "✅ Spot {plaza_id} approved and added to the map.",
        "admin_rejected_status": "❌ Spot {plaza_id} rejected.",
        "inline_prompt_btn": "Search or share location",
    },
}

BOT_COMMANDS: dict[str, list[BotCommand]] = {
    "es": [
        BotCommand("parking", "Plazas de aparcamiento PMR cercanas"),
        BotCommand("food", "Restaurantes y bares accesibles"),
        BotCommand("toilets", "Baños públicos adaptados"),
        BotCommand("shopping", "Supermercados y tiendas accesibles"),
        BotCommand("leisure", "Cultura y ocio accesible"),
        BotCommand("newparking", "Añadir una nueva plaza PMR al mapa"),
        BotCommand("lang", "Cambiar idioma (es/en)"),
        BotCommand("cancel", "Cancelar la operación actual"),
        BotCommand("help", "Mostrar ayuda"),
    ],
    "en": [
        BotCommand("parking", "Nearby disabled parking spots"),
        BotCommand("food", "Accessible restaurants and bars"),
        BotCommand("toilets", "Accessible public toilets"),
        BotCommand("shopping", "Accessible supermarkets and shops"),
        BotCommand("leisure", "Accessible leisure and culture"),
        BotCommand("newparking", "Submit a new PMR parking spot"),
        BotCommand("lang", "Change language (es/en)"),
        BotCommand("cancel", "Cancel current operation"),
        BotCommand("help", "Show help"),
    ],
}


def detect_language(language_code: str | None) -> str:
    """Detect supported bot language from Telegram client language_code."""
    if language_code and not language_code.lower().startswith("es"):
        return "en"
    return "es"


def resolve_user_lang(
    update: Update | None,
    context: ContextTypes.DEFAULT_TYPE | None,
    db: Database | None = None,
) -> str:
    """Resolve user language from session cache, SQLite preferences, or Telegram client."""
    user_data = getattr(context, "user_data", None)
    if isinstance(user_data, dict):
        cached = user_data.get("lang")
        if cached in SUPPORTED_LANGUAGES:
            return cached

    effective_user = getattr(update, "effective_user", None)
    if effective_user is None and getattr(update, "inline_query", None) is not None:
        effective_user = update.inline_query.from_user

    if db is not None and effective_user is not None:
        prefs = db.get_user_prefs(effective_user.id)
        if prefs and prefs.get("lang") in SUPPORTED_LANGUAGES:
            lang = str(prefs["lang"])
            if isinstance(user_data, dict):
                user_data["lang"] = lang
            return lang

    lang_code = getattr(effective_user, "language_code", None)
    lang = detect_language(lang_code)
    if isinstance(user_data, dict):
        user_data["lang"] = lang
    return lang


def get_text(lang: str, key: str, **kwargs: Any) -> str:
    """Fetch localized template string and format optional arguments."""
    lang_dict = TEXTS.get(lang, TEXTS["es"])
    template = lang_dict.get(key, TEXTS["es"][key])
    return template.format(**kwargs) if kwargs else template


def format_radius(meters: int) -> str:
    """Format a radius in meters into a human-friendly string."""
    if meters >= 1000 and meters % 1000 == 0:
        return f"{meters // 1000} km"
    return f"{meters} m"
