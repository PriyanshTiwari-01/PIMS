# PIMS Modernization Progress

- [x] **Phase 1**: `chore: .gitignore, remove __pycache__ and committed .db files, move old app to /legacy, add PROGRESS.md`
- [x] **Phase 2**: `chore: project scaffold (FastAPI app, config, SQLite engine with WAL, requirements.txt, pytest setup)`
- [ ] **Phase 3**: `feat(db): SQLAlchemy models + first Alembic migration + seed script`
- [ ] **Phase 4**: `feat(auth): hashed passwords, session login/logout, roles, login rate limit`
- [ ] **Phase 5**: `feat(medicines): service layer + CRUD, search, sort, pagination + tests`
- [ ] **Phase 6**: `feat(batches): batches and ISO expiry handling + tests`
- [ ] **Phase 7**: `feat(stock): stock movements ledger and adjust flow + tests`
- [ ] **Phase 8**: `feat(alerts): low-stock and expiry alerts + dashboard stats + tests`
- [ ] **Phase 9**: `feat(data): CSV import/export + legacy inventory.db migration + tests`
- [ ] **Phase 10**: `test: raise coverage, edge cases, fix bugs found`
- [ ] **Phase 11**: `feat(ui): base layout, CSS tokens, dark mode, login page`
- [ ] **Phase 12**: `feat(ui): dashboard (stat cards, SVG charts) and inventory page (table, filters, pagination, add/edit drawer)`
- [ ] **Phase 13**: `feat(ui): alerts, movements, suppliers, settings pages`
- [ ] **Phase 14**: `polish: accessibility, empty/error states, responsive pass, README rewrite (setup, run commands, structure), remove /legacy and docs/BRIEF.md, tag v2.0.0`
