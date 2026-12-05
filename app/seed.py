"""Idempotent database seed script for local development and demo data."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.security import hash_password, is_obvious_default_password
from app.database import SessionLocal
from app.models import AuditLog, Batch, Medicine, StockMovement, Supplier, User


def seed_database(
    db: Session,
    *,
    reference_date: date | None = None,
    app_settings: Settings | None = None,
) -> dict[str, int]:
    """Populate initial users, suppliers, medicines, batches, and stock movements idempotently.

    Reads initial credentials from Settings (.env / environment variables) and refuses
    to seed if the initial admin password is missing or set to an obvious default.
    Returns counts of newly created records per entity type.
    """
    runtime_settings = app_settings or get_settings()
    admin_username = runtime_settings.initial_admin_username.strip()
    admin_password = runtime_settings.initial_admin_password
    if not admin_username:
        raise ValueError("INITIAL_ADMIN_USERNAME must not be empty.")
    if is_obvious_default_password(admin_password):
        raise ValueError(
            "INITIAL_ADMIN_PASSWORD must be set in .env or environment to a strong, "
            "non-default password before seeding."
        )

    user_specs: list[tuple[str, str, str, str]] = [
        (admin_username, "Pharmacy Administrator", "admin", admin_password),
    ]

    pharm_username = runtime_settings.initial_pharmacist_username.strip()
    pharm_password = runtime_settings.initial_pharmacist_password
    if pharm_password:
        if not pharm_username:
            raise ValueError("INITIAL_PHARMACIST_USERNAME must not be empty.")
        if is_obvious_default_password(pharm_password):
            raise ValueError(
                "INITIAL_PHARMACIST_PASSWORD must not be an obvious default or placeholder."
            )
        user_specs.append(
            (pharm_username, "Lead Pharmacist", "pharmacist", pharm_password)
        )

    today = reference_date or date.today()
    created = {
        "users": 0,
        "suppliers": 0,
        "medicines": 0,
        "batches": 0,
        "stock_movements": 0,
    }
    users_by_name: dict[str, User] = {}
    for username, full_name, role, raw_password in user_specs:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            user = User(
                username=username,
                full_name=full_name,
                password_hash=hash_password(raw_password),
                role=role,
                is_active=True,
                must_reset_password=True,
            )
            db.add(user)
            db.flush()
            created["users"] += 1
        users_by_name[username] = user

    supplier_specs = [
        {
            "name": "MedLine Pharmaceuticals",
            "contact_name": "R. Deshmukh",
            "phone": "+1-555-0142",
            "email": "orders@medline-pharma.example",
            "address": "410 Commerce Parkway, Suite 200",
        },
        {
            "name": "Apex Healthcare Supply",
            "contact_name": "S. Nair",
            "phone": "+1-555-0188",
            "email": "supply@apexhealth.example",
            "address": "88 Industrial Blvd, Building B",
        },
        {
            "name": "CareWell Distributors",
            "contact_name": "M. Alvarez",
            "phone": "+1-555-0195",
            "email": "dispatch@carewell.example",
            "address": "125 Harbor Road",
        },
    ]
    suppliers_by_name: dict[str, Supplier] = {}
    for spec in supplier_specs:
        supplier = db.scalar(select(Supplier).where(Supplier.name == spec["name"]))
        if supplier is None:
            supplier = Supplier(**spec)
            db.add(supplier)
            db.flush()
            created["suppliers"] += 1
        suppliers_by_name[spec["name"]] = supplier

    medicine_specs = [
        {
            "name": "Amoxicillin",
            "generic_name": "Amoxicillin Trihydrate",
            "form": "Capsule",
            "strength": "500mg",
            "sku": "MED-AMX-500",
            "supplier_name": "MedLine Pharmaceuticals",
            "reorder_level": 25,
            "batches": [
                ("AMX-2026-01", today - timedelta(days=120), today + timedelta(days=365), Decimal("12.50"), 120),
                ("AMX-2025-09", today - timedelta(days=340), today + timedelta(days=20), Decimal("12.00"), 18),
            ],
        },
        {
            "name": "Paracetamol",
            "generic_name": "Acetaminophen",
            "form": "Tablet",
            "strength": "650mg",
            "sku": "MED-PCM-650",
            "supplier_name": "Apex Healthcare Supply",
            "reorder_level": 40,
            "batches": [
                ("PCM-2026-04", today - timedelta(days=90), today + timedelta(days=480), Decimal("4.25"), 200),
            ],
        },
        {
            "name": "Metformin",
            "generic_name": "Metformin Hydrochloride",
            "form": "Tablet",
            "strength": "500mg",
            "sku": "MED-MET-500",
            "supplier_name": "MedLine Pharmaceuticals",
            "reorder_level": 30,
            "batches": [
                ("MET-2026-02", today - timedelta(days=150), today + timedelta(days=50), Decimal("8.75"), 15),
            ],
        },
        {
            "name": "Azithromycin Oral Suspension",
            "generic_name": "Azithromycin",
            "form": "Syrup",
            "strength": "200mg/5mL",
            "sku": "MED-AZM-200",
            "supplier_name": "CareWell Distributors",
            "reorder_level": 15,
            "batches": [
                ("AZM-2025-11", today - timedelta(days=300), today + timedelta(days=75), Decimal("16.40"), 10),
            ],
        },
        {
            "name": "Insulin Glargine",
            "generic_name": "Insulin Glargine",
            "form": "Injection",
            "strength": "100U/mL",
            "sku": "MED-INS-100",
            "supplier_name": "Apex Healthcare Supply",
            "reorder_level": 10,
            "batches": [
                ("INS-2026-03", today - timedelta(days=60), today + timedelta(days=240), Decimal("45.00"), 24),
            ],
        },
        {
            "name": "Salbutamol Inhaler",
            "generic_name": "Albuterol Sulfate",
            "form": "Inhaler",
            "strength": "100mcg",
            "sku": "MED-SLB-100",
            "supplier_name": "CareWell Distributors",
            "reorder_level": 12,
            "batches": [
                ("SLB-2024-07", today - timedelta(days=600), today - timedelta(days=10), Decimal("19.90"), 6),
            ],
        },
    ]

    admin_user = users_by_name[admin_username]
    for spec in medicine_specs:
        supplier = suppliers_by_name[spec["supplier_name"]]
        medicine = db.scalar(select(Medicine).where(Medicine.sku == spec["sku"]))
        if medicine is None:
            medicine = Medicine(
                name=spec["name"],
                generic_name=spec["generic_name"],
                form=spec["form"],
                strength=spec["strength"],
                sku=spec["sku"],
                supplier_id=supplier.id,
                reorder_level=spec["reorder_level"],
            )
            db.add(medicine)
            db.flush()
            created["medicines"] += 1

        for batch_no, mfg_date, expiry_date, unit_price, quantity in spec["batches"]:
            existing_batch = db.scalar(
                select(Batch).where(
                    Batch.medicine_id == medicine.id,
                    Batch.batch_no == batch_no,
                )
            )
            if existing_batch is None:
                batch = Batch(
                    medicine_id=medicine.id,
                    supplier_id=supplier.id,
                    batch_no=batch_no,
                    mfg_date=mfg_date,
                    expiry_date=expiry_date,
                    unit_price=unit_price,
                    quantity=quantity,
                )
                db.add(batch)
                db.flush()
                created["batches"] += 1

                movement = StockMovement(
                    medicine_id=medicine.id,
                    batch_id=batch.id,
                    user_id=admin_user.id,
                    movement_type="in",
                    quantity_delta=quantity,
                    quantity_after=quantity,
                    reason="Initial seed stock",
                    reference="SEED",
                )
                db.add(movement)
                created["stock_movements"] += 1

    if any(created.values()):
        db.add(
            AuditLog(
                user_id=admin_user.id,
                action="seed.completed",
                entity_type="system",
                entity_id=None,
                details=json.dumps(created),
            )
        )

    db.commit()
    return created


def main() -> None:
    """CLI entrypoint for `python -m app.seed`."""
    with SessionLocal() as db:
        counts = seed_database(db)
    print(f"Seed complete: {counts}")


if __name__ == "__main__":
    main()
