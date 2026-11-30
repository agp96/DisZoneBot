# ♿ DisZoneBot

**DisZoneBot** is a lightweight, async Telegram bot serving as a global accessibility radar. It helps users locate nearby disabled parking spaces (PMR) and wheelchair-accessible points of interest in real time.

Try it on Telegram: **[@DisZoneBot](https://t.me/DisZoneBot)**

---

## 🚀 Features
- **Disabled Parking Finder (`/parking`)**: Combines a fast non-blocking local `cKDTree` spatial index (SQLite) with real-time global fallback across multiple **OpenStreetMap Overpass** mirrors and smart `<15 m` clustering (`(N spots)`).
- **Accessibility Radar**: Finds wheelchair-accessible restaurants, toilets, shops, and leisure venues via **Wheelmap / Accessibility Cloud**.
- **Text & Address Search**: Type any street or place name directly to geocode it (Photon with Nominatim fallback) and search around it.
- **Interactive Maps & Multi-Navigator**: Tap any `📍` pin button to receive an interactive Telegram venue pin with direct links to **Google Maps**, **Waze**, and **Apple Maps**.
- **Inline Mode (`@DisZoneBot`)**: Search and share accessible places directly inside any Telegram chat (`@DisZoneBot parking Hospital La Paz`, `@DisZoneBot food Sol Madrid`, or using live inline location).
- **Community Submissions (`/newparking`)**: Users can submit unmapped PMR spots with duplicate (`<15 m`) and rate-limit protection for administrator approval.
- **Bilingual Support (`es` / `en`)**: Automatic client language detection on any entry point plus `/lang` switcher.

---

## 🛠️ Commands
- `/parking` — ♿ Search for Disabled Parking spots (PMR)
- `/food` — 🍽️ Search for accessible Restaurants & Bars
- `/toilets` — 🚻 Search for accessible Public Toilets
- `/shopping` — 🛒 Search for accessible Supermarkets & Shops
- `/leisure` — 🏛️ Search for accessible Leisure & Culture
- `/newparking` — 📍 Submit a new PMR spot to the community map
- `/lang` — 🌐 Switch language (`es` / `en`)
- `/cancel` — 🚫 Cancel current operation
- `/help` — Show usage instructions
- `/stats` — Admin statistics panel (restricted to `ADMIN_ID`)

---

## 📁 Project Structure
```text
DisZoneBot/
├── main.py                  # Application entrypoint & lifecycle hooks
├── diszone/
│   ├── config.py            # Environment & runtime settings
│   ├── i18n.py              # ES/EN translations & auto language detection
│   ├── db.py                # SQLite schema (WAL), user prefs & spatial queries
│   ├── spatial.py           # cKDTree spatial index, deduplication & clustering
│   ├── services/
│   │   ├── overpass.py      # Overpass mirrors + TTL cache
│   │   ├── wheelmap.py      # Accessibility Cloud client
│   │   └── geocoding.py     # Photon + Nominatim geocoding + TTL cache
│   └── handlers/
│       ├── commands.py      # Command handlers & dynamic categories
│       ├── search.py        # Search, location, geocoding, pagination & map pins
│       ├── admin.py         # Admin moderation callbacks
│       ├── inline.py        # InlineQueryHandler (@DisZoneBot)
│       ├── rendering.py     # Shared HTML message & keyboard rendering
│       └── errors.py        # Global error handler
├── scripts/
│   └── clean_db.py          # Idempotent mojibake repair & <5 m deduplication
└── tests/                   # pytest + pytest-asyncio unit tests
```

---

## ⚙️ Deployment (Docker / Local)

1. **Configure environment variables** in `.env`:
   ```env
   TELEGRAM_TOKEN=your_telegram_bot_token
   ADMIN_ID=your_telegram_numeric_id
   WHEELMAP_TOKEN=your_accessibility_cloud_read_token
   DATA_DIR=/app/data
   ```

2. **Deploy with Docker Compose**:
   Place an optional pre-populated `plazas.db` inside `./data/` (or leave `./data/` empty for automatic SQLite initialization), then run:
   ```bash
   docker compose up -d --build
   ```

3. **Run DB cleanup (optional, for existing databases)**:
   ```bash
   python scripts/clean_db.py --db ./data/plazas.db
   ```

4. **Run tests & linter locally**:
   ```bash
   pytest
   ruff check .
   ```

---

## 📝 License
Code: MIT License · Data: ODbL (OpenStreetMap)
