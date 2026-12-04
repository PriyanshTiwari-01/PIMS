# Architecture & Engineering Decisions

This log records implementation decisions made during the modernization of PIMS.

## Phase 1
- **Legacy app placement**: Moved all Tkinter/CustomTkinter source files (`Pharmacy_Inventory/*.py`, `Pharmacy_Inventory/README.md`) and desktop icon assets (`icon2.png`, `login.ico`, `main.ico`) directly into `/legacy/` so the repository root stays clean for the FastAPI application. Kept `miniproject_record.docx` and `miniproject_record.pdf` untouched at root as historical project documentation.
- **Database & bytecode cleanup**: Removed all committed `.db` files (`inventory.db`, `pharmacy.db`, `Pharmacy_Inventory/inventory.db`) and `Pharmacy_Inventory/__pycache__/*.pyc` from git tracking and working tree, and added `*.db*` and `__pycache__/` patterns to `.gitignore`. Phase 9's legacy migration utility will accept any path to an old `inventory.db` (and tests will generate clean SQLite fixtures on the fly).

## Phase 2
- **Dependency management & environment**: Created an isolated `.venv` (ignored in `.gitignore`) and pinned tested top-level packages in `requirements.txt`. Chose `argon2-cffi` (over `bcrypt`) for password hashing as preferred in modern Python stacks and allowed by the brief.
- **SQLite PRAGMAs & Alembic naming convention**: Configured `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, and `PRAGMA busy_timeout=5000` via a SQLAlchemy `connect` event listener in `app/database.py`. Configured a deterministic `MetaData(naming_convention=...)` on `Base` so Alembic SQLite batch migrations produce stable constraint names.
- **App factory & test isolation**: Implemented `create_app(database_url=...)` in `app/main.py` alongside `app/config.py` (`pydantic-settings`) and file-backed temporary SQLite fixtures in `tests/conftest.py` (so WAL mode is genuinely exercised rather than `:memory:` journal mode). Disabled FastAPI's native OpenTelemetry instrumentation (`telemetry={"tracing": False, "metrics": False, "logs": False}`) to avoid a `TypeError` incompatibility between `fastapi==0.165.1` and `opentelemetry-api==1.46.0` on `_logs.get_logger`.

## Phase 3
- **Schema & constraints**: Modeled `users` (`role IN ('admin', 'pharmacist')`, `must_reset_password`), `suppliers`, `medicines` (`reorder_level` per item, default 10), `batches` (unique `(medicine_id, batch_no)`, ISO `Date` for `mfg_date`/`expiry_date`, `Numeric(10, 2)` for `unit_price`), `stock_movements` (`in`/`out`/`adjust`, non-zero `quantity_delta`, `quantity_after >= 0`), and `audit_log`. Preserved history on user deletion via `ON DELETE SET NULL` on `stock_movements.user_id` and `audit_log.user_id`.
- **Alembic setup**: Configured `alembic/env.py` with `render_as_batch=True` and `create_db_engine(...)` so migrations honor SQLite WAL mode, `foreign_keys=ON`, and `DATABASE_URL` environment overrides.
- **Seed script (`app/seed.py`)**: Implemented idempotent seeding (`python -m app.seed`) that hashes passwords with `argon2-cffi` (reading `PIMS_SEED_ADMIN_PASSWORD` / `PIMS_SEED_PHARMACIST_PASSWORD` from env, or defaulting to non-trivial dev credentials with `must_reset_password=True`) and records initial batch quantities via `stock_movements` rows so inventory quantity is never written without ledger history.

## Phase 4
- **Authentication & signed cookies (`app/core/security.py`)**: Implemented Argon2id password hashing/verification (reused by `app/seed.py`), `itsdangerous.URLSafeTimedSerializer` session tokens stored in `httpOnly` `SameSite=Lax` cookies, and a thread-safe sliding-window `LoginRateLimiter` keyed by `(client_ip, username)` attached to `app.state.rate_limiter` for per-app test isolation.
- **RBAC & user management (`app/dependencies.py`, `app/services/auth_service.py`, `app/routers/auth.py`, `app/routers/users.py`)**: Added `get_current_user` (verifies signature, expiry, and `is_active` against the database on every request), `require_roles` (`require_admin`, `require_staff`), `/api/auth/{login,logout,me,change-password}`, and admin-only `/api/users` endpoints with self-deactivation and last-admin protection plus `AuditLog` entries for auth/user events.

## Phase 5
- **Medicine service & aggregation (`app/services/medicine_service.py`)**: Implemented SQL-level batch aggregation (`total_quantity`, `batch_count`, `earliest_expiry` preferring in-stock batches) via outer-joined subqueries so search, filtering (`form`, `supplier_id`, `active_only`, `low_stock_only`), sorting, and pagination execute cleanly without N+1 queries.
- **Ledger-safe deletion & RBAC (`app/routers/medicines.py`)**: Pharmacists and admins can search/view/create/update medicines; hard deletion is restricted to admins and blocked (`409 Conflict`) whenever stock on hand or `stock_movements` history exists, encouraging `soft=true` deactivation instead. Extracted `app/services/audit_helper.py` for shared audit logging.

## Phase 6
- **Strict ISO-8601 dates & expiry buckets (`app/core/dates.py`)**: Enforced `YYYY-MM-DD` date validation on batch creation and updates (rejecting legacy `DD-MM-YYYY` strings and ensuring `expiry_date > mfg_date`). Added `classify_expiry` and `expiry_window_bounds` to categorize batches into `expired`, `expiring_30`, `expiring_60`, `expiring_90`, and `ok`.
- **Ledger-safe batch creation & updates (`app/services/batch_service.py`, `app/schemas/batch.py`, `app/routers/batches.py`)**: Creating a batch with `initial_quantity > 0` atomically writes an `'in'` `StockMovement` row; `BatchUpdateRequest` uses `extra="forbid"` without a `quantity` field so batch quantities can never be overwritten directly. Default listing sorts by `expiry_date asc` (FEFO) and supports `/api/medicines/{medicine_id}/batches`.

## Phase 7
- **Immutable ledger & atomic stock mutations (`app/services/stock_service.py`, `app/schemas/stock.py`, `app/routers/stock.py`)**: Every stock change (`in`, `out`, `adjust`) atomically updates `Batch.quantity`, writes a `StockMovement` row with `quantity_delta` and `quantity_after`, and logs an `AuditLog` entry.
- **Adjust flow & FEFO dispensing**: `POST /api/batches/{batch_id}/adjust` accepts either a signed `quantity_delta` or a physical count `new_quantity` (computing delta and rejecting zero-change adjustments). `POST /api/stock/dispense` supports targeted batch dispensing or automatic FEFO allocation across non-expired batches in `expiry_date asc` order, blocking expired or insufficient stock without partial mutation.

## Phase 8
- **Low-stock & expiry alerts (`app/services/alert_service.py`, `app/schemas/alerts.py`, `app/routers/alerts.py`)**: Low-stock alerts inspect active medicines where `total_quantity <= reorder_level`, distinguish `out_of_stock` vs `low_stock`, expose `non_expired_quantity` and `deficit`, and sort critical shortages first. Expiry alerts use `classify_expiry` / `expiry_window_bounds` (`expired`, `expiring_30`, `expiring_60`, `expiring_90`) ordered FEFO and exclude zero-stock batches by default.
- **Dashboard statistics (`/api/dashboard/stats`)**: Aggregates catalog KPIs, `total_inventory_value` (`Numeric` quantized to 2dp), `stock_by_form`, 5-bucket `expiry_breakdown`, configurable `movement_trend` (`trend_days` 1–90), and `recent_movements` ready for Phase 12 cards and inline SVG charts.
