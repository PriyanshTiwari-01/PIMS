# PIMS — Pharmacy Inventory Management System (v2.0.0)

PIMS is a calm, auditable web application for clinic and pharmacy inventory operations built with **FastAPI**, **SQLAlchemy 2.x**, **Alembic**, **SQLite (WAL mode)**, **Jinja2**, and locally vendored **HTMX**.

## Key Features

- **Batch-Level FEFO Inventory**: Tracks medicines with per-item reorder levels and batches with strict ISO-8601 (`YYYY-MM-DD`) manufacturing and expiry dates, sorted First-Expired, First-Out.
- **Immutable Stock Movement Ledger**: Batch quantities are never overwritten directly. Every receipt (`in`), FEFO dispense (`out`), or physical count adjustment (`adjust`) writes an atomic `stock_movements` row and an `audit_log` entry.
- **Dashboard & Inline SVG Analytics**: KPI summary cards, HTMX-switchable 7/14/30-day stock movement grouped bar chart, batch expiry health donut chart, dosage-form distribution chart, and priority watchlist.
- **Stock & Expiry Alerts**: Low-stock and out-of-stock tracking alongside Expired, <=30d, 31-60d, and 61-90d expiry buckets with one-click expired batch write-off.
- **Suppliers Directory**: Manage pharmaceutical vendors, contact metadata, linked medicine/batch counts, and soft deactivation.
- **Role-Based Access Control & Security**: Argon2id password hashing (`argon2-cffi`), signed `httpOnly` `SameSite=Lax` session cookies, login rate limiting, `admin` vs `pharmacist` roles, and forced password reset flags.
- **CSV Import/Export & Legacy Migration**: UTF-8 CSV export/import with dry-run validation and a CLI/UI migration tool for legacy Tkinter `inventory.db` files (`DD-MM-YYYY` to ISO dates, forced password reset for migrated users).
- **Local-Only Assets & Light/Dark Theme**: Vendored Inter font and HTMX with zero external CDN dependencies and a persistent light/dark theme toggle.

## Tech Stack

- **Runtime**: Python 3.11+ (tested on Python 3.13)
- **Web & Templates**: FastAPI, Jinja2, HTMX 2.0.4 (vendored), hand-written CSS with design tokens
- **Database & Migrations**: SQLite (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`), SQLAlchemy 2.x, Alembic
- **Validation & Security**: Pydantic v2, `pydantic-settings`, `argon2-cffi`, `itsdangerous`
- **Testing**: `pytest`, `pytest-cov`, `httpx`

## Project Structure

```text
PIMS/
├── alembic/                  # Alembic migration environment and versions
├── alembic.ini               # Alembic configuration
├── app/
│   ├── config.py             # Environment-backed Pydantic settings
│   ├── database.py           # SQLAlchemy engine, WAL/FK PRAGMAs, Base metadata
│   ├── dependencies.py       # Auth, role guards, IP & rate-limiter dependencies
│   ├── main.py               # FastAPI app factory, error handlers, router wiring
│   ├── migrate_legacy.py     # CLI entrypoint for legacy inventory.db migration
│   ├── seed.py               # Idempotent database seed script
│   ├── core/                 # Dates/expiry buckets, domain exceptions, Argon2 & cookies
│   ├── models/               # SQLAlchemy ORM models (users, medicines, batches, etc.)
│   ├── routers/              # JSON REST API (/api/*) and HTML/HTMX UI routes
│   ├── schemas/              # Pydantic v2 request/response schemas
│   ├── services/             # Business logic, ledger, alerts, CSV/migration, SVG charts
│   ├── static/               # Vendored HTMX, Inter WOFF2 font, CSS tokens, JS
│   └── templates/            # Jinja2 pages, error template, and HTMX drawer/table partials
├── docs/
│   └── DECISIONS.md          # Architecture and engineering decision log
├── PROGRESS.md               # Phase-by-phase modernization checklist
├── pyproject.toml            # Pytest and coverage configuration
├── requirements.txt          # Pinned Python dependencies
└── tests/                    # Automated API, service, migration, and UI test suite
```

## Setup & Installation

### 1. Create a virtual environment and install dependencies

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables (`.env`)

Copy `.env.example` to `.env` and set a strong random `SECRET_KEY` plus your initial seed credentials:

```powershell
Copy-Item .env.example .env
```

At minimum, replace the placeholder values in `.env`:
- `SECRET_KEY` — Long random string (`python -c "import secrets; print(secrets.token_urlsafe(32))"`)
- `INITIAL_ADMIN_USERNAME` / `INITIAL_ADMIN_PASSWORD` — Initial administrator account credentials
- `INITIAL_PHARMACIST_USERNAME` / `INITIAL_PHARMACIST_PASSWORD` — Optional initial pharmacist account credentials
- `COOKIE_SECURE` — Keep `false` for local HTTP development; set `true` behind HTTPS in production

The application refuses to start if `SECRET_KEY` is missing/default or if `INITIAL_ADMIN_PASSWORD` is left at an obvious default or placeholder.

### 3. Apply database migrations

```bash
alembic upgrade head
```

### 4. Seed initial users and sample pharmacy data

```bash
python -m app.seed
```

Seeded accounts are created with `must_reset_password=True`, and administrator accounts with a default or reset-flagged password are required to change their password before accessing the system.

## Running the Application

Start the development server with Uvicorn:

```bash
uvicorn app.main:app --reload
```

Or directly via the virtual environment on Windows:
```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Then open `http://127.0.0.1:8000` in your browser and sign in.

- **Health check**: `GET /health`
- **API documentation (OpenAPI)**: `http://127.0.0.1:8000/docs`

## Configuration (Environment Variables)

Settings in `app/config.py` can be set via environment variables or a `.env` file at the project root:

- `DATABASE_URL` — SQLite connection string (default: `sqlite:///./pims.db`)
- `SECRET_KEY` — Session signing secret (required; must be at least 16 characters and not a placeholder/default)
- `COOKIE_SECURE` — Set `true` behind HTTPS (default: `false` for local HTTP)
- `INITIAL_ADMIN_USERNAME` / `INITIAL_ADMIN_PASSWORD` — Initial admin account credentials for `python -m app.seed`
- `INITIAL_PHARMACIST_USERNAME` / `INITIAL_PHARMACIST_PASSWORD` — Optional initial pharmacist account credentials for `python -m app.seed`
- `SESSION_MAX_AGE_SECONDS` — Session lifetime in seconds (default: `28800`)
- `LOGIN_RATE_LIMIT_ATTEMPTS` / `LOGIN_RATE_LIMIT_WINDOW_SECONDS` — Login throttling (default: `5` attempts / `300` seconds)

## Legacy `inventory.db` Migration

To migrate an older SQLite `inventory.db` via CLI (or upload it in **Settings** as an Admin):

```bash
python -m app.migrate_legacy path/to/inventory.db --dry-run
python -m app.migrate_legacy path/to/inventory.db
```

## Running Tests

```bash
pytest --cov=app --cov-report=term-missing
```
