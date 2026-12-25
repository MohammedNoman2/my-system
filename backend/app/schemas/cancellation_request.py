from datetime import datetime
from decimal import Decimal
from typing import List, Optional
from pydantic import BaseModel
from app.models.cancellation_request import CancellationStatus
from app.models.financial import PaymentMethod


class CancellationRequestCreate(BaseModel):
    reason: str = ""
    proposed_refund: Decimal = Decimal("0.00")


class CancellationCancelNowCreate(BaseModel):
    reason: str = ""
    proposed_refund: Decimal = Decimal("0.00")
    approved_refund: Optional[Decimal] = None
    note: Optional[str] = None


class CancellationApproveRequest(BaseModel):
    approved_refund: Optional[Decimal] = None
    note: Optional[str] = None


class CancellationRejectRequest(BaseModel):
    reason: str = ""


class CancellationDisburseRequest(BaseModel):
    payment_method: PaymentMethod = PaymentMethod.CASH
    reference_number: Optional[str] = None


class CancellationRequestResponse(BaseModel):
    id: int
    request_number: str
    booking_id: int
    ticket_number: str
    customer_id: int
    customer_name: str
    currency: str
    status: CancellationStatus
    reason: str
    proposed_refund: Decimal
    approved_refund: Optional[Decimal] = None
    cash_paid_amount: Decimal
    retained_penalty: Decimal
    approval_note: Optional[str] = None
    requested_by: int
    requested_by_name: str
    requested_at: datetime
    approved_by: Optional[int] = None
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = None
    is_self_approved: bool
    rejection_reason: Optional[str] = None
    decided_by: Optional[int] = None
    decided_at: Optional[datetime] = None
    disbursed_by: Optional[int] = None
    disbursed_by_name: Optional[str] = None
    disbursed_at: Optional[datetime] = None
    disbursement_transaction_id: Optional[int] = None
    disbursement_shift_id: Optional[int] = None

    class Config:
        from_attributes = True


class CancellationRequestListResponse(BaseModel):
    items: List[CancellationRequestResponse]
    total: int
    page: int
    limit: int
