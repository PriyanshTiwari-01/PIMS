PROJECT
Modernize the Pharmacy Inventory Management System. Current state (verify by
reading /Pharmacy_Inventory): Tkinter/CustomTkinter desktop app, SQLite
inventory.db with MEDICINES(ID, NAME, BATCH_NO, FORM, MANUFACTURED_DATE,
EXPIRY_DATE, PRICE, QUANTITY) and USERS(ID, USERNAME, PASSWORD). Problems:
plaintext passwords, default admin/admin123, dates stored as DD-MM-YYYY text,
hardcoded low-stock threshold (<5), no tests, no stock history, committed
__pycache__ and .db files, duplicated UI code.

HARD CONSTRAINTS
1. Database stays SQLite (WAL mode, foreign_keys=ON).
2. Keep old features: login, add/update/delete/search medicines, dashboard stats,
   stock alerts, about page.
3. Stack: Python 3.11+, FastAPI, SQLAlchemy 2.x, Alembic, Pydantic v2,
   argon2-cffi or bcrypt, signed session cookie (httpOnly), Jinja2 templates,
   HTMX (vendored into /static, no CDN), hand-written CSS with design tokens.
   NO Node/npm, NO React, NO Docker.
4. No AI features, chatbots, sparkle icons or "AI" wording anywhere.
5. Keep old desktop code in /legacy until phase 14.

DESIGN (strict)
- Calm, professional pharmacy/clinic software. Must not look like an "AI product".
- NO purple, violet, indigo or magenta. No neon, glassmorphism or glowing gradients.
- Light: background #F6F7F4, surface #FFFFFF, text #14212B, primary teal #0F766E,
  warning #B45309, danger #B42318, success #15803D, border #E3E6E1.
- Dark theme with toggle (remembered), slate backgrounds, same teal accent.
- Font: Inter (vendored locally). 8px grid, 10-12px radius, subtle shadows.
- Left sidebar (Dashboard, Inventory, Stock Alerts, Movements, Suppliers, Settings),
  top bar with search and user menu. Responsive, keyboard accessible, empty
  states, toasts, confirm dialogs for deletes. Charts as inline SVG.

BACKEND TARGET
- Tables: users (role admin|pharmacist), medicines (reorder_level per item),
  batches (batch_no, mfg_date, expiry_date ISO, price, quantity),
  stock_movements (in/out/adjust, reason, user, timestamp), suppliers, audit_log.
- Medicines CRUD with search, sort, pagination. Alerts: low stock, expiring in
  30/60/90 days, expired. Dashboard stats. CSV import/export.
- Quantity is never overwritten: every change writes a stock_movement row.
- Validation, consistent error pages, role-based access, login rate limiting.
- Migration script from the old inventory.db (DD-MM-YYYY to ISO dates, force
  password reset for old users).
- pytest suite, aim for 85%+ coverage on the backend.

PHASES (one commit each)
 1. chore: .gitignore, remove __pycache__ and committed .db files, move old app to /legacy, add PROGRESS.md
 2. chore: project scaffold (FastAPI app, config, SQLite engine with WAL, requirements.txt, pytest setup)
 3. feat(db): SQLAlchemy models + first Alembic migration + seed script
 4. feat(auth): hashed passwords, session login/logout, roles, login rate limit
 5. feat(medicines): service layer + CRUD, search, sort, pagination + tests
 6. feat(batches): batches and ISO expiry handling + tests
 7. feat(stock): stock movements ledger and adjust flow + tests
 8. feat(alerts): low-stock and expiry alerts + dashboard stats + tests
 9. feat(data): CSV import/export + legacy inventory.db migration + tests
10. test: raise coverage, edge cases, fix bugs found
11. feat(ui): base layout, CSS tokens, dark mode, login page
12. feat(ui): dashboard (stat cards, SVG charts) and inventory page (table, filters, pagination, add/edit drawer)
13. feat(ui): alerts, movements, suppliers, settings pages
14. polish: accessibility, empty/error states, responsive pass, README rewrite
    (setup, run commands, structure), remove /legacy and docs/BRIEF.md, tag v2.0.0
