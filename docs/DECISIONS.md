# Architecture & Engineering Decisions

This log records implementation decisions made during the modernization of PIMS.

## Phase 1
- **Legacy app placement**: Moved all Tkinter/CustomTkinter source files (`Pharmacy_Inventory/*.py`, `Pharmacy_Inventory/README.md`) and desktop icon assets (`icon2.png`, `login.ico`, `main.ico`) directly into `/legacy/` so the repository root stays clean for the FastAPI application. Kept `miniproject_record.docx` and `miniproject_record.pdf` untouched at root as historical project documentation.
- **Database & bytecode cleanup**: Removed all committed `.db` files (`inventory.db`, `pharmacy.db`, `Pharmacy_Inventory/inventory.db`) and `Pharmacy_Inventory/__pycache__/*.pyc` from git tracking and working tree, and added `*.db*` and `__pycache__/` patterns to `.gitignore`. Phase 9's legacy migration utility will accept any path to an old `inventory.db` (and tests will generate clean SQLite fixtures on the fly).
