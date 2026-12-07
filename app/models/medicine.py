"""Medicine catalog model with per-item reorder levels."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.batch import Batch
    from app.models.stock_movement import StockMovement
    from app.models.supplier import Supplier


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Medicine(Base):
    """Catalog entry for a medicine (stock is tracked per batch)."""

    __tablename__ = "medicines"
    __table_args__ = (
        CheckConstraint("reorder_level >= 0", name="non_negative_reorder_level"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    generic_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    form: Mapped[str] = mapped_column(String(60), nullable=False)
    strength: Mapped[str | None] = mapped_column(String(60), nullable=True)
    sku: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    supplier_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reorder_level: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    supplier: Mapped["Supplier | None"] = relationship(back_populates="medicines")
    batches: Mapped[list["Batch"]] = relationship(
        back_populates="medicine", cascade="all, delete-orphan", passive_deletes=True
    )
    stock_movements: Mapped[list["StockMovement"]] = relationship(
        back_populates="medicine", cascade="all, delete-orphan", passive_deletes=True
    )
