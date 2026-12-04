# Architecture & Engineering Decisions

This log records implementation decisions made during the modernization of PIMS.

## Phase 1
- **Legacy app placement**: Moved all Tkinter/CustomTkinter source files (`Pharmacy_Inventory/*.py`, `Pharmacy_Inventory/README.md`) and desktop icon assets (`icon2.png`, `login.ico`, `main.ico`) directly into `/legacy/` so the repository root stays clean for the FastAPI application. Kept `miniproject_record.docx` and `miniproject_record.pdf` untouched at root as historical project documentation.
- **Database & bytecode cleanup**: Removed all committed `.db` files (`inventory.db`, `pharmacy.db`, `Pharmacy_Inventory/inventory.db`) and `Pharmacy_Inventory/__pycache__/*.pyc` from git tracking and working tree, and added `*.db*` and `__pycache__/` patterns to `.gitignore`. Phase 9's legacy migration utility will accept any path to an old `inventory.db` (and tests will generate clean SQLite fixtures on the fly).

## Phase 2
- **Dependency management & environment**: Created an isolated `.venv` (ignored in `.gitignore`) and pinned tested top-level packages in `requirements.txt`. Chose `argon2-cffi` (over `bcrypt`) for password hashing as preferred in modern Python stacks and allowed by the brief.
- **SQLite PRAGMAs & Alembic naming convention**: Configured `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, and `PRAGMA busy_timeout=5000` via a SQLAlchemy `connect` event listener in `app/database.py`. Configured a deterministic `MetaData(naming_convention=...)` on `Base` so Alembic SQLite batch migrations produce stable constraint names.
- **App factory & test isolation**: Implemented `create_app(database_url=...)` in `app/main.py` alongside `app/config.py` (`pydantic-settings`) and file-backed temporary SQLite fixtures in `tests/conftest.py` (so WAL mode is genuinely exercised rather than `:memory:` journal mode). Disabled FastAPI's native OpenTelemetry instrumentation (`telemetry={"tracing": False, "metrics": False, "logs": False}`) to avoid a `TypeError` incompatibility between `fastapi==0.165.1` and `opentelemetry-api==1.46.0` on `_logs.get_logger`.
