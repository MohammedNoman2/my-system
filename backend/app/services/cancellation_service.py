from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, Optional
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import office_today
from app.models.booking import Booking, BookingStatus
from app.models.cancellation_request import CancellationRequest, CancellationStatus
from app.models.customer import Customer
from app.models.financial import EntityType, FinancialTransaction, PaymentMethod, TransactionType
from app.models.supplier import Supplier
from app.models.user import User
from app.services.accounting_service import (
    AccountingMismatchException,
    create_journal_entry,
    get_account_by_code,
    get_cash_balance_with_lock,
    get_entity_account,
    get_entity_balance,
    get_payment_channel_account,
)
from app.services.counter_service import get_next_reference_number
from app.services.shift_service import require_open_shift


async def get_open_cancellation_request(
    db: AsyncSession, booking_id: int
) -> Optional[CancellationRequest]:
    """جلب أي طلب إلغاء مفتوح (بانتظار الاعتماد أو بانتظار الصرف) على الحجز."""
    res = await db.execute(
        select(CancellationRequest).where(
            CancellationRequest.booking_id == booking_id,
            CancellationRequest.status.in_(
                [
                    CancellationStatus.PENDING_APPROVAL,
                    CancellationStatus.APPROVED_PENDING_DISBURSEMENT,
                ]
            ),
        )
    )
    return res.scalars().first()


def compute_cash_paid_amount(booking: Booking) -> Decimal:
    """احتساب المبلغ المدفوع نقداً/فعلياً القابل للاسترداد بعد خصم الرصيد الدائن المستهلك."""
    credit_applied_amt = Decimal(str(getattr(booking, "credit_applied", None) or 0)).quantize(Decimal("0.01"))
    return max(
        Decimal("0.00"),
        (Decimal(str(booking.paid_amount)) - credit_applied_amt).quantize(Decimal("0.01")),
    )


async def execute_booking_cancellation(
    db: AsyncSession,
    booking: Booking,
    *,
    approved_refund: Decimal,
    reason: str,
    requested_by_id: int,
) -> Dict[str, Decimal]:
    """تنفيذ الإلغاء المحاسبي للحجز عند الاعتماد مع إبقاء الاسترداد المعتمد رصيداً دائناً للعميل حتى الصرف."""
    stmt = (
        select(Booking)
        .where(Booking.id == booking.id)
        .with_for_update()
        .options(selectinload(Booking.customer))
    )
    locked_booking = (await db.execute(stmt)).scalar_one_or_none()
    if not locked_booking:
        raise HTTPException(status_code=404, detail="الحجز غير موجود")

    if locked_booking.status == BookingStatus.CANCELLED:
        raise HTTPException(status_code=400, detail="الحجز ملغي مسبقاً")

    refund_dec = Decimal(str(approved_refund)).quantize(Decimal("0.01"))
    credit_applied_amt = Decimal(str(getattr(locked_booking, "credit_applied", None) or 0)).quantize(Decimal("0.01"))
    cash_paid_amt = compute_cash_paid_amount(locked_booking)

    if refund_dec < Decimal("0.00"):
        raise HTTPException(status_code=400, detail="المبلغ المعتمد للاسترداد لا يمكن أن يكون سالباً")
    if refund_dec > cash_paid_amt:
        raise HTTPException(
            status_code=400,
            detail=f"المبلغ المسترد نقداً ({refund_dec}) لا يمكن أن يتجاوز المبلغ المدفوع نقداً ({cash_paid_amt})",
        )

    curr_str = locked_booking.currency or "YER"
    orig_remaining = Decimal(str(locked_booking.remaining_amount)).quantize(Decimal("0.01"))
    now = datetime.now(timezone.utc)

    locked_booking.status = BookingStatus.CANCELLED
    locked_booking.cancelled_at = now
    locked_booking.cancelled_by = requested_by_id
    locked_booking.cancellation_reason = reason
    locked_booking.refund_amount = refund_dec
    locked_booking.remaining_amount = Decimal("0.00")

    customer = locked_booking.customer
    je_cancel_ref = await get_next_reference_number(db, "JE")
    cust_acc = await get_entity_account(
        db, "customer", locked_booking.customer_id, curr_str, customer.name if customer else ""
    )
    sales_acc = await get_account_by_code(db, f"4101-{curr_str}")
    cancel_fee_acc = await get_account_by_code(db, f"4201-{curr_str}")

    cancel_lines = [
        {"account_id": sales_acc.id, "debit": Decimal(str(locked_booking.selling_price)), "credit": Decimal("0.0000")},
    ]

    cust_credit_reversal = (orig_remaining + credit_applied_amt).quantize(Decimal("0.01"))
    if cust_credit_reversal > Decimal("0.00"):
        cancel_lines.append(
            {"account_id": cust_acc.id, "debit": Decimal("0.0000"), "credit": cust_credit_reversal}
        )

    # Keep approved refund as customer credit balance until actual disbursement
    if refund_dec > Decimal("0.00"):
        cancel_lines.append(
            {"account_id": cust_acc.id, "debit": Decimal("0.0000"), "credit": refund_dec}
        )

    retained_penalty = (cash_paid_amt - refund_dec).quantize(Decimal("0.01"))
    if retained_penalty > Decimal("0.00"):
        cancel_lines.append(
            {"account_id": cancel_fee_acc.id, "debit": Decimal("0.0000"), "credit": retained_penalty}
        )

    if Decimal(str(locked_booking.cost_price or 0)) > Decimal("0.00") and locked_booking.supplier_id:
        cogs_acc = await get_account_by_code(db, f"5101-{curr_str}")
        supp_acc = await get_entity_account(db, "supplier", locked_booking.supplier_id, curr_str)
        cost_dec = Decimal(str(locked_booking.cost_price))
        cancel_lines.append(
            {"account_id": supp_acc.id, "debit": cost_dec, "credit": Decimal("0.0000")}
        )
        cancel_lines.append(
            {"account_id": cogs_acc.id, "debit": Decimal("0.0000"), "credit": cost_dec}
        )

    total_debit = sum(Decimal(str(l["debit"])) for l in cancel_lines)
    total_credit = sum(Decimal(str(l["credit"])) for l in cancel_lines)
    if total_debit != total_credit:
        raise AccountingMismatchException(
            f"قيد إلغاء الحجز غير متوازن: مدين {total_debit} != دائن {total_credit}"
        )

    await create_journal_entry(
        session=db,
        entry_number=je_cancel_ref,
        reference_type="CANCEL",
        reference_id=locked_booking.ticket_number,
        currency=curr_str,
        description=f"قيد إلغاء الحجز {locked_booking.ticket_number} - المسترد المعتمد: {refund_dec} {curr_str} - السبب: {reason}",
        lines_data=cancel_lines,
    )

    if customer:
        customer.balance = await get_entity_balance(db, "customer", customer.id)
    if locked_booking.supplier_id:
        supp_obj = await db.get(Supplier, locked_booking.supplier_id)
        if supp_obj:
            supp_obj.balance = await get_entity_balance(db, "supplier", supp_obj.id)

    return {
        "cash_paid_amt": cash_paid_amt,
        "approved_refund": refund_dec,
        "retained_penalty": retained_penalty,
    }


async def disburse_cancellation_refund(
    db: AsyncSession,
    request_row: CancellationRequest,
    *,
    actor: User,
    payment_method: PaymentMethod = PaymentMethod.CASH,
    reference_number: Optional[str] = None,
) -> FinancialTransaction:
    """صرف مبلغ الاسترداد المعتمد من الوردية المفتوحة وتوليد سند صرف وقيد REFUND_DISBURSEMENT."""
    shift = await require_open_shift(db, actor.id)
    amount = Decimal(str(request_row.approved_refund or 0)).quantize(Decimal("0.01"))
    if amount <= Decimal("0.00"):
        raise HTTPException(status_code=400, detail="لا يوجد مبلغ مستحق للصرف في هذا الطلب")

    curr_str = request_row.currency or "YER"
    channel_acc = await get_payment_channel_account(db, payment_method, curr_str)
    if channel_acc.code.startswith("1101-"):
        current_cash_balance = await get_cash_balance_with_lock(db, curr_str)
        if amount > current_cash_balance:
            raise HTTPException(
                status_code=400,
                detail=f"رصيد الصندوق النقدي ({current_cash_balance} {curr_str}) لا يكفي لاسترداد ({amount})",
            )

    booking = await db.get(Booking, request_row.booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="الحجز المرتبط بالطلب غير موجود")
    customer = await db.get(Customer, booking.customer_id)
    if not customer:
        raise HTTPException(status_code=404, detail="العميل المرتبط بالحجز غير موجود")

    cust_acc = await get_entity_account(db, "customer", customer.id, curr_str, customer.name)
    je_ref = await get_next_reference_number(db, "JE")
    disb_lines = [
        {"account_id": cust_acc.id, "debit": amount, "credit": Decimal("0.0000")},
        {"account_id": channel_acc.id, "debit": Decimal("0.0000"), "credit": amount},
    ]
    await create_journal_entry(
        session=db,
        entry_number=je_ref,
        reference_type="REFUND_DISBURSEMENT",
        reference_id=request_row.request_number,
        currency=curr_str,
        description=f"صرف استرداد إلغاء الحجز {booking.ticket_number} ({request_row.request_number})",
        lines_data=disb_lines,
    )

    py_ref = await get_next_reference_number(db, "PY")
    refund_record = FinancialTransaction(
        transaction_id=py_ref,
        type=TransactionType.PAYMENT_OUT,
        entity_type=EntityType.CUSTOMER,
        entity_id=customer.id,
        amount=amount,
        currency=curr_str,
        payment_method=payment_method,
        reference_number=reference_number,
        notes=f"صرف استرداد إلغاء الحجز {booking.ticket_number} ({request_row.request_number}): {request_row.reason}",
        transaction_date=office_today(),
        booking_id=booking.id,
        created_by=actor.id,
        shift_id=shift.id,
    )
    db.add(refund_record)
    await db.flush()

    customer.balance = await get_entity_balance(db, "customer", customer.id)

    request_row.disbursement_transaction_id = refund_record.id
    request_row.disbursement_shift_id = shift.id
    return refund_record
