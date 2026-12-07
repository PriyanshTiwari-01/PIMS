"""Immutable stock movement ledger recording every inventory quantity change."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.batch import Batch
    from app.models.medicine import Medicine
    from app.models.user import User


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StockMovement(Base):
    """Ledger entry for stock receipts ('in'), dispenses ('out'), and adjustments ('adjust')."""

    __tablename__ = "stock_movements"
    __table_args__ = (
        CheckConstraint(
            "movement_type IN ('in', 'out', 'adjust')", name="valid_movement_type"
        ),
        CheckConstraint("quantity_delta != 0", name="nonzero_quantity_delta"),
        CheckConstraint("quantity_after >= 0", name="non_negative_quantity_after"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    movement_type: Mapped[str] = mapped_column(String(16), nullable=False)
    quantity_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_after: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, index=True
    )

    medicine: Mapped["Medicine"] = relationship(back_populates="stock_movements")
    batch: Mapped["Batch"] = relationship(back_populates="stock_movements")
    user: Mapped["User | None"] = relationship(back_populates="stock_movements")
