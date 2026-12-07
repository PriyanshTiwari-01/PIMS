# PIMS — Pharmacy Inventory Management System

PIMS is a local web application for managing clinic or small pharmacy stock. It tracks medicines, batch-level manufacturing and expiry dates, suppliers, stock receipts, First-Expired, First-Out (FEFO) dispensing, physical count adjustments, and low-stock or expiry alerts. It uses SQLite for storage, provides both a server-rendered HTMX interface and a JSON REST API, and bundles all frontend assets locally with no external CDN requests.

## Features

- **Batch-Level FEFO Inventory**: Stores medicines with configurable reorder levels and batches with ISO-8601 (`YYYY-MM-DD`) manufacturing and expiry dates, dispensing oldest-expiring stock first.
- **Stock Movement Ledger and Audit Log**: Batch quantities are changed through recorded receipts (`in`), FEFO dispenses (`out`), or physical count adjustments (`adjust`), each creating a `stock_movements` row and an `audit_log` entry.
- **Dashboard and Inline SVG Charts**: Displays KPI summary cards, an HTMX-switchable 7/14/30-day stock movement chart, an expiry health breakdown, a dosage-form distribution chart, and a priority watchlist.
- **Stock and Expiry Alerts**: Surfaces out-of-stock, low-stock, expired, `<= 30 days`, `31–60 days`, and `61–90 days` batches, with one-click write-off for expired batches.
- **Suppliers Directory**: Manages vendor contact details, linked medicine and batch counts, and soft deactivation.
- **Authentication and Role-Based Access**: Uses Argon2id password hashing (`argon2-cffi`), signed `httpOnly` `SameSite=Lax` session cookies, IP-based login rate limiting, and `admin` / `pharmacist` roles.
- **CSV Import/Export and Legacy Migration**: Supports UTF-8 CSV export and import (with dry-run validation) as well as a CLI and Settings UI importer for older Tkinter `inventory.db` SQLite files.
- **Responsive UI and Theme Toggle**: Uses locally vendored HTMX and Inter font, slide-over drawers, a collapsible mobile navigation menu, and a persistent light/dark theme toggle.

## Screenshots

### Dashboard (Light Theme)

![PIMS Dashboard in light theme](docs/screenshots/dashboard.png)

### Inventory

![PIMS Medicine Inventory](docs/screenshots/inventory.png)

### Stock & Expiry Alerts

![PIMS Stock and Expiry Alerts](docs/screenshots/alerts.png)

### Dark Theme

![PIMS Dashboard in dark theme](docs/screenshots/dashboard-dark.png)

### Mobile / Phone-Width View

<img src="docs/screenshots/mobile-dashboard.png" alt="PIMS Dashboard at phone width" width="320">

## Tech Stack

- **Runtime**: Python 3.11+ (CI tests on Python 3.11; verified locally on Python 3.13)
- **Web & UI**: FastAPI, Uvicorn, Jinja2, HTMX 2.0.4 (vendored), hand-written CSS with design tokens
- **Database & Migrations**: SQLite (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`), SQLAlchemy 2.x, Alembic
- **Validation & Security**: Pydantic v2, `pydantic-settings`, `argon2-cffi`, `itsdangerous`
- **Testing**: `pytest`, `pytest-cov`, `httpx`

## Project Structure

```text
PIMS/
├── .github/workflows/        # GitHub Actions CI configuration
├── alembic/                  # Alembic migration environment and versions
├── alembic.ini               # Alembic configuration
├── app/
│   ├── config.py             # Environment-backed Pydantic settings
│   ├── database.py           # SQLAlchemy engine, WAL/FK PRAGMAs, Base metadata
│   ├── dependencies.py       # Auth, role guards, IP & rate-limiter dependencies
│   ├── main.py               # FastAPI app factory, error handlers, router wiring
│   ├── migrate_legacy.py     # CLI entrypoint for legacy inventory.db migration
│   ├── seed.py               # Idempotent database seed script
│   ├── core/                 # Dates/expiry buckets, exceptions, limits, Argon2 & cookies
│   ├── models/               # SQLAlchemy ORM models (users, medicines, batches, etc.)
│   ├── routers/              # JSON REST API (/api/*) and HTML/HTMX UI routes
│   ├── schemas/              # Pydantic v2 request/response schemas
│   ├── services/             # Business logic, ledger, alerts, CSV/migration, SVG charts
│   ├── static/               # Vendored HTMX, Inter WOFF2 font, CSS tokens, JS
│   └── templates/            # Jinja2 pages, error template, and HTMX partials
├── docs/
│   ├── DECISIONS.md          # Architecture and engineering decision log
│   └── screenshots/          # Application screenshots
├── PROGRESS.md               # Phase-by-phase modernization checklist
├── pyproject.toml            # Pytest and coverage configuration
├── requirements.txt          # Pinned Python dependencies
└── tests/                    # Automated API, service, migration, and UI test suite
```

## Setup and Running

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

### 2. Configure `.env`

Copy `.env.example` to `.env`:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and replace the placeholder values:

- `SECRET_KEY`: Random string of at least 16 characters (for example, `python -c "import secrets; print(secrets.token_urlsafe(32))"`).
- `INITIAL_ADMIN_USERNAME` / `INITIAL_ADMIN_PASSWORD`: Initial administrator credentials used by `python -m app.seed`.
- `INITIAL_PHARMACIST_USERNAME` / `INITIAL_PHARMACIST_PASSWORD`: Optional initial pharmacist credentials used by `python -m app.seed`.
- `COOKIE_SECURE`: Keep `false` for local HTTP access; set `true` only when serving behind HTTPS.

The application refuses to start if `SECRET_KEY` is missing or left at a placeholder value, or if `INITIAL_ADMIN_PASSWORD` / `INITIAL_PHARMACIST_PASSWORD` is an obvious default.

### 3. Run database migrations

```bash
alembic upgrade head
```

### 4. Seed initial users and sample data

```bash
python -m app.seed
```

Seeded accounts are created with `must_reset_password=True`. Administrators are redirected to change their password on first sign-in before accessing the rest of the application.

### 5. Start the application

```bash
uvicorn app.main:app --reload
```

Or without activating the virtual environment on Windows:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` in a browser and sign in.

- Health check: `GET /health`
- OpenAPI docs: `http://127.0.0.1:8000/docs`

## Running Tests

Run the full test suite:

```bash
pytest
```

With line coverage report:

```bash
pytest --cov=app --cov-report=term-missing
```

`pyproject.toml` sets `testpaths = ["tests"]` and `addopts = "-v"`.

## Opening the App from a Phone on the Same Wi-Fi

To reach PIMS from a mobile browser on the same local network:

1. **Bind Uvicorn to all interfaces** using `--host 0.0.0.0`:

   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

2. **Find the host PC's IPv4 address**:
   - **Windows**: Run `ipconfig` in PowerShell or Command Prompt and check the `IPv4 Address` line under your active Wi-Fi or Ethernet adapter (for example, `192.168.1.42`).
   - **macOS**: Run `ipconfig getifaddr en0` (for Wi-Fi).
   - **Linux**: Run `hostname -I` and use the local LAN address.

3. **Open the URL on your phone**: Connect the phone to the same Wi-Fi network and visit `http://<PC-IPv4>:8000` (for example, `http://192.168.1.42:8000`). Make sure `COOKIE_SECURE=false` in `.env` while using plain HTTP on a local network, or the browser will not send the session cookie.

4. **Windows Firewall note**: Windows Defender Firewall blocks unsolicited inbound connections to Python/Uvicorn on port `8000` by default, especially when the Wi-Fi network profile is set to **Public**. If the page times out on your phone:
   - Ensure the PC's Wi-Fi network profile is set to **Private** in Windows Network Settings.
   - Allow Python through Windows Defender Firewall for Private networks when prompted, or add an inbound TCP rule for port `8000` scoped to the **Private** profile (and remove or disable the rule when you no longer need phone access).

## Default Roles

PIMS enforces two user roles (`admin` and `pharmacist`):

| Role | Default Username (`.env`) | Permissions |
| --- | --- | --- |
| `admin` | `admin` (`INITIAL_ADMIN_USERNAME`) | Full access: all stock, medicine, batch, alert, supplier, and CSV operations, plus deleting/deactivating medicines and suppliers, creating/updating users (`/settings`, `/api/users`), and running legacy `inventory.db` migration. Seeded admins must reset their password on first sign-in. |
| `pharmacist` | `pharmacist` (`INITIAL_PHARMACIST_USERNAME`) | Operational access: view dashboard and movements, add/edit medicines and batches, receive/dispense/adjust stock, write off expired batches, add/edit suppliers, export/import CSV, and change their own password. Cannot delete medicines or suppliers, manage user accounts, or run legacy database migration. |

## Legacy `inventory.db` Migration

To import an older Tkinter `inventory.db` database via CLI (or upload it from **Settings** as an `admin`):

```bash
python -m app.migrate_legacy path/to/inventory.db --dry-run
python -m app.migrate_legacy path/to/inventory.db
```

## License

This project is licensed under the [MIT License](LICENSE).
