"""Batch model tracking lot numbers, ISO dates, price, and quantity."""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.medicine import Medicine
    from app.models.stock_movement import StockMovement
    from app.models.supplier import Supplier


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Batch(Base):
    """Individual stock batch for a medicine with ISO manufacturing/expiry dates."""

    __tablename__ = "batches"
    __table_args__ = (
        UniqueConstraint("medicine_id", "batch_no", name="uq_batches_medicine_batch_no"),
        CheckConstraint("unit_price >= 0", name="non_negative_unit_price"),
        CheckConstraint("quantity >= 0", name="non_negative_quantity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    batch_no: Mapped[str] = mapped_column(String(80), nullable=False)
    mfg_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, default=Decimal("0.00"))
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    medicine: Mapped["Medicine"] = relationship(back_populates="batches")
    supplier: Mapped["Supplier | None"] = relationship(back_populates="batches")
    stock_movements: Mapped[list["StockMovement"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", passive_deletes=True
    )
