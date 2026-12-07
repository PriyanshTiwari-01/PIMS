"""CLI entrypoint for migrating a legacy inventory.db into PIMS."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.core.exceptions import DomainError
from app.database import SessionLocal
from app.services.legacy_migration import migrate_legacy_db


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and run legacy inventory.db migration."""
    parser = argparse.ArgumentParser(
        description="Migrate a legacy Tkinter PIMS inventory.db into the modern SQLite schema."
    )
    parser.add_argument("legacy_db", type=Path, help="Path to the legacy inventory.db file")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and compute migration counts without committing changes.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output migration report as JSON.",
    )
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        try:
            report = migrate_legacy_db(db, args.legacy_db, dry_run=args.dry_run)
        except DomainError as exc:
            print(f"Migration failed: {exc}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(report.model_dump(), indent=2))
    else:
        print(
            f"Migration {'(dry-run) ' if report.dry_run else ''}complete: "
            f"users_migrated={report.users_migrated}, users_skipped={report.users_skipped}, "
            f"medicines_created={report.medicines_created}, batches_created={report.batches_created}, "
            f"batches_skipped={report.batches_skipped}, movements={report.stock_movements_created}, "
            f"warnings={len(report.warnings)}, errors={len(report.errors)}"
        )
    return 0 if not report.errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
