"""Pydantic v2 schemas for CSV import/export and legacy inventory.db migration."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

ExportScope = Literal["inventory", "movements"]
DuplicateBatchPolicy = Literal["skip", "adjust"]


class CsvRowError(BaseModel):
    """Validation or import error for a specific CSV row."""

    row_number: int
    field: str | None = None
    message: str


class CsvImportResponse(BaseModel):
    """Summary of a CSV inventory import (or dry-run validation)."""

    dry_run: bool
    rows_processed: int
    suppliers_created: int
    medicines_created: int
    medicines_updated: int
    batches_created: int
    batches_skipped: int
    batches_adjusted: int
    stock_movements_created: int
    errors: list[CsvRowError]


class LegacyMigrationIssue(BaseModel):
    """Warning or row-level error encountered during legacy inventory.db migration."""

    table: str
    row_id: int | None = None
    message: str


class LegacyMigrationReport(BaseModel):
    """Summary report returned by legacy inventory.db migration."""

    source_path: str
    dry_run: bool
    users_migrated: int
    users_skipped: int
    medicines_created: int
    medicines_reused: int
    batches_created: int
    batches_skipped: int
    stock_movements_created: int
    warnings: list[LegacyMigrationIssue]
    errors: list[LegacyMigrationIssue]
