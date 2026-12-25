from datetime import datetime, timezone
import enum
from decimal import Decimal
from typing import Optional
from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base


class CancellationStatus(str, enum.Enum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED_PENDING_DISBURSEMENT = "approved_pending_disbursement"
    COMPLETED = "completed"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class CancellationRequest(Base):
    __tablename__ = "cancellation_requests"
    __table_args__ = (
        Index(
            "uq_cancellation_one_open_per_booking",
            "booking_id",
            unique=True,
            sqlite_where=text("status IN ('pending_approval', 'approved_pending_disbursement')"),
            postgresql_where=text("status IN ('pending_approval', 'approved_pending_disbursement')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    request_number: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    booking_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("bookings.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    currency: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[CancellationStatus] = mapped_column(
        Enum(CancellationStatus, values_callable=lambda obj: [e.value for e in obj]),
        default=CancellationStatus.PENDING_APPROVAL,
        index=True,
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_refund: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0.00"))
    requested_by: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    approved_refund: Mapped[Optional[Decimal]] = mapped_column(Numeric(18, 2), nullable=True)
    approval_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    approved_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_self_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    disbursed_by: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    disbursed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    disbursement_transaction_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("financial_transactions.id"), nullable=True
    )
    disbursement_shift_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("cash_shifts.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    booking = relationship("Booking", foreign_keys=[booking_id])
    requester = relationship("User", foreign_keys=[requested_by])
    approver = relationship("User", foreign_keys=[approved_by])
    disburser = relationship("User", foreign_keys=[disbursed_by])
