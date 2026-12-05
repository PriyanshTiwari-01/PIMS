"""CSV export/import and legacy inventory.db migration API endpoints."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationDomainError
from app.core.limits import MAX_SQLITE_INT
from app.database import get_db
from app.dependencies import get_client_ip, require_admin, require_staff
from app.models import User
from app.schemas.data import (
    CsvImportResponse,
    DuplicateBatchPolicy,
    ExportScope,
    LegacyMigrationReport,
)
from app.services import data_service
from app.services.legacy_migration import migrate_legacy_db

router = APIRouter(prefix="/api/data", tags=["data"])


@router.get("/export/csv")
def export_csv(
    scope: ExportScope = Query(default="inventory"),
    include_empty_medicines: bool = Query(default=True),
    active_only: bool | None = Query(default=None),
    medicine_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    batch_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _user: User = Depends(require_staff),
) -> Response:
    """Export inventory catalog/batches or stock movements ledger as a UTF-8 CSV download."""
    if scope == "movements":
        csv_body = data_service.export_movements_csv(
            db, medicine_id=medicine_id, batch_id=batch_id
        )
        filename = "pims-stock-movements.csv"
    else:
        csv_body = data_service.export_inventory_csv(
            db,
            include_empty_medicines=include_empty_medicines,
            active_only=active_only,
        )
        filename = "pims-inventory.csv"

    return Response(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import/csv", response_model=CsvImportResponse)
async def import_csv(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=False),
    on_duplicate_batch: DuplicateBatchPolicy = Query(default="skip"),
    strict: bool = Query(default=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_staff),
    client_ip: str = Depends(get_client_ip),
) -> CsvImportResponse:
    """Import medicines and batches from an uploaded CSV file with ledger-safe stock tracking."""
    raw_bytes = await file.read()
    try:
        csv_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationDomainError("CSV file must be UTF-8 encoded.") from exc

    result = data_service.import_inventory_csv(
        db,
        csv_text=csv_text,
        actor=current_user,
        filename=file.filename,
        dry_run=dry_run,
        on_duplicate_batch=on_duplicate_batch,
        strict=strict,
        ip_address=client_ip,
    )
    if dry_run:
        db.rollback()
    return result


@router.post("/migrate-legacy", response_model=LegacyMigrationReport)
async def migrate_legacy_database(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_admin: User = Depends(require_admin),
    client_ip: str = Depends(get_client_ip),
) -> LegacyMigrationReport:
    """Migrate an uploaded legacy inventory.db SQLite file (admin only)."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise ValidationDomainError("Uploaded legacy database file is empty.")

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "legacy_inventory.db"
        db_path.write_bytes(raw_bytes)
        report = migrate_legacy_db(
            db,
            db_path,
            actor=current_admin,
            dry_run=dry_run,
            ip_address=client_ip,
        )
        if dry_run:
            db.rollback()
        return report
