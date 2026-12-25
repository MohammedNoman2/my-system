from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user, require_accountant_or_admin, require_admin, require_booking_role
from app.core.database import get_db
from app.models.booking import Booking, BookingStatus
from app.models.cancellation_request import CancellationRequest, CancellationStatus
from app.models.user import User, UserRole
from app.schemas.cancellation_request import (
    CancellationApproveRequest,
    CancellationCancelNowCreate,
    CancellationDisburseRequest,
    CancellationRejectRequest,
    CancellationRequestCreate,
    CancellationRequestListResponse,
    CancellationRequestResponse,
)
from app.services.cancellation_service import (
    compute_cash_paid_amount,
    disburse_cancellation_refund,
    execute_booking_cancellation,
    get_open_cancellation_request,
)
from app.services.counter_service import get_next_reference_number
from app.utils.audit import log_audit_event

router = APIRouter(tags=["Cancellation Requests"])


def _format_request(req: CancellationRequest) -> CancellationRequestResponse:
    booking = req.booking
    customer = booking.customer if booking else None
    cash_paid = compute_cash_paid_amount(booking) if booking else Decimal("0.00")
    ref_val = req.approved_refund if req.approved_refund is not None else req.proposed_refund
    retained = max(Decimal("0.00"), (cash_paid - Decimal(str(ref_val or 0))).quantize(Decimal("0.01")))
    return CancellationRequestResponse(
        id=req.id,
        request_number=req.request_number,
        booking_id=req.booking_id,
        ticket_number=booking.ticket_number if booking else "--",
        customer_id=booking.customer_id if booking else 0,
        customer_name=customer.name if customer else "--",
        currency=req.currency,
        status=req.status,
        reason=req.reason,
        proposed_refund=req.proposed_refund,
        approved_refund=req.approved_refund,
        cash_paid_amount=cash_paid,
        retained_penalty=retained,
        approval_note=req.approval_note,
        requested_by=req.requested_by,
        requested_by_name=req.requester.full_name if req.requester else "--",
        requested_at=req.requested_at,
        approved_by=req.approved_by,
        approved_by_name=req.approver.full_name if req.approver else None,
        approved_at=req.approved_at,
        is_self_approved=req.is_self_approved,
        rejection_reason=req.rejection_reason,
        decided_by=req.decided_by,
        decided_at=req.decided_at,
        disbursed_by=req.disbursed_by,
        disbursed_by_name=req.disburser.full_name if req.disburser else None,
        disbursed_at=req.disbursed_at,
        disbursement_transaction_id=req.disbursement_transaction_id,
        disbursement_shift_id=req.disbursement_shift_id,
    )


async def _load_request_with_relations(db: AsyncSession, req_id: int) -> CancellationRequest:
    stmt = (
        select(CancellationRequest)
        .where(CancellationRequest.id == req_id)
        .execution_options(populate_existing=True)
        .options(
            selectinload(CancellationRequest.booking).selectinload(Booking.customer),
            selectinload(CancellationRequest.requester),
            selectinload(CancellationRequest.approver),
            selectinload(CancellationRequest.disburser),
        )
    )
    return (await db.execute(stmt)).scalar_one()


@router.post("/bookings/{id}/cancellation-requests", response_model=CancellationRequestResponse, status_code=status.HTTP_201_CREATED)
async def create_cancellation_request(
    id: int,
    data: CancellationRequestCreate,
    request: Request,
    current_user: User = Depends(require_booking_role),
    db: AsyncSession = Depends(get_db),
):
    clean_reason = (data.reason or "").strip()
    if len(clean_reason) < 5:
        raise HTTPException(status_code=400, detail="سبب طلب الإلغاء إلزامي (5 أحرف على الأقل)")

    proposed_dec = Decimal(str(data.proposed_refund)).quantize(Decimal("0.01"))
    if proposed_dec < Decimal("0.00"):
        raise HTTPException(status_code=400, detail="المبلغ المقترح للاسترداد لا يمكن أن يكون سالباً")

    stmt = (
        select(Booking)
        .where(Booking.id == id)
        .with_for_update()
        .options(selectinload(Booking.customer))
    )
    booking = (await db.execute(stmt)).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="الحجز غير موجود")

    if booking.status == BookingStatus.CANCELLED:
        raise HTTPException(status_code=400, detail="الحجز ملغي مسبقاً")

    existing_open = await get_open_cancellation_request(db, booking.id)
    if existing_open:
        raise HTTPException(status_code=400, detail="يوجد طلب إلغاء مفتوح على هذا الحجز")

    cash_paid_amt = compute_cash_paid_amount(booking)
    if proposed_dec > cash_paid_amt:
        raise HTTPException(
            status_code=400,
            detail=f"المبلغ المسترد نقداً ({proposed_dec}) لا يمكن أن يتجاوز المبلغ المدفوع نقداً ({cash_paid_amt})",
        )

    cr_num = await get_next_reference_number(db, "CR")
    now = datetime.now(timezone.utc)
    req_row = CancellationRequest(
        request_number=cr_num,
        booking_id=booking.id,
        currency=booking.currency or "YER",
        status=CancellationStatus.PENDING_APPROVAL,
        reason=clean_reason,
        proposed_refund=proposed_dec,
        requested_by=current_user.id,
        requested_at=now,
        created_at=now,
    )
    db.add(req_row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="يوجد طلب إلغاء مفتوح على هذا الحجز")

    await log_audit_event(
        db,
        "CREATE",
        "cancellation_requests",
        user=current_user,
        record_id=req_row.id,
        new_data={
            "request_number": cr_num,
            "booking_id": booking.id,
            "proposed_refund": float(proposed_dec),
            "reason": clean_reason,
        },
        request=request,
    )
    await db.commit()
    loaded = await _load_request_with_relations(db, req_row.id)
    return _format_request(loaded)


@router.get("/cancellation-requests", response_model=CancellationRequestListResponse)
async def list_cancellation_requests(
    status_filter: Optional[CancellationStatus] = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(CancellationRequest)
        .options(
            selectinload(CancellationRequest.booking).selectinload(Booking.customer),
            selectinload(CancellationRequest.requester),
            selectinload(CancellationRequest.approver),
            selectinload(CancellationRequest.disburser),
        )
        .order_by(desc(CancellationRequest.created_at), desc(CancellationRequest.id))
    )
    count_stmt = select(func.count(CancellationRequest.id))

    if current_user.role == UserRole.EMPLOYEE:
        vis_filter = or_(
            CancellationRequest.requested_by == current_user.id,
            CancellationRequest.status == CancellationStatus.APPROVED_PENDING_DISBURSEMENT,
        )
        stmt = stmt.where(vis_filter)
        count_stmt = count_stmt.where(vis_filter)

    if status_filter is not None:
        stmt = stmt.where(CancellationRequest.status == status_filter)
        count_stmt = count_stmt.where(CancellationRequest.status == status_filter)

    total = int((await db.execute(count_stmt)).scalar_one() or 0)
    offset = (page - 1) * limit
    rows = (await db.execute(stmt.offset(offset).limit(limit))).scalars().all()

    return CancellationRequestListResponse(
        items=[_format_request(r) for r in rows],
        total=total,
        page=page,
        limit=limit,
    )


@router.get("/cancellation-requests/{id}", response_model=CancellationRequestResponse)
async def get_cancellation_request(
    id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(CancellationRequest)
        .where(CancellationRequest.id == id)
        .options(
            selectinload(CancellationRequest.booking).selectinload(Booking.customer),
            selectinload(CancellationRequest.requester),
            selectinload(CancellationRequest.approver),
            selectinload(CancellationRequest.disburser),
        )
    )
    req_row = (await db.execute(stmt)).scalar_one_or_none()
    if not req_row:
        raise HTTPException(status_code=404, detail="طلب الإلغاء غير موجود")

    if current_user.role == UserRole.EMPLOYEE and not (
        req_row.requested_by == current_user.id
        or req_row.status == CancellationStatus.APPROVED_PENDING_DISBURSEMENT
    ):
        raise HTTPException(status_code=403, detail="ليس لديك صلاحية لعرض طلب الإلغاء هذا")

    return _format_request(req_row)


@router.post("/cancellation-requests/{id}/approve", response_model=CancellationRequestResponse)
async def approve_cancellation_request(
    id: int,
    data: CancellationApproveRequest,
    request: Request,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(CancellationRequest).where(CancellationRequest.id == id).with_for_update()
    req_row = (await db.execute(stmt)).scalar_one_or_none()
    if not req_row:
        raise HTTPException(status_code=404, detail="طلب الإلغاء غير موجود")

    if req_row.status != CancellationStatus.PENDING_APPROVAL:
        raise HTTPException(status_code=400, detail="لا يمكن اعتماد طلب ليس في حالة انتظار الاعتماد")

    is_self = req_row.requested_by == current_user.id
    if is_self and current_user.role == UserRole.ACCOUNTANT:
        raise HTTPException(status_code=403, detail="لا يجوز اعتماد طلب قدّمته بنفسك")

    proposed_dec = Decimal(str(req_row.proposed_refund)).quantize(Decimal("0.01"))
    approved_dec = (
        Decimal(str(data.approved_refund)).quantize(Decimal("0.01"))
        if data.approved_refund is not None
        else proposed_dec
    )

    clean_note = (data.note or "").strip() if data.note else None
    if approved_dec != proposed_dec and len(clean_note or "") < 5:
        raise HTTPException(
            status_code=400,
            detail="يجب إدخال ملاحظة مكتوبة (5 أحرف على الأقل) عند تعديل مبلغ الاسترداد",
        )

    booking = await db.get(Booking, req_row.booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="الحجز المرتبط بالطلب غير موجود")

    prev_booking_status = booking.status.value if hasattr(booking.status, "value") else str(booking.status)
    prev_booking_paid = float(booking.paid_amount or 0)

    await execute_booking_cancellation(
        db,
        booking,
        approved_refund=approved_dec,
        reason=req_row.reason,
        requested_by_id=req_row.requested_by,
    )

    await log_audit_event(
        db,
        "UPDATE",
        "bookings",
        user=current_user,
        record_id=booking.id,
        old_data={"status": prev_booking_status, "paid": prev_booking_paid},
        new_data={
            "action": "cancel",
            "status": "cancelled",
            "refund_amount": float(approved_dec),
            "cancellation_request": req_row.request_number,
            "requested_by_id": req_row.requested_by,
            "approved_by_id": current_user.id,
            "is_self_approved": is_self,
        },
        request=request,
    )

    now = datetime.now(timezone.utc)
    req_row.approved_refund = approved_dec
    req_row.approval_note = clean_note
    req_row.approved_by = current_user.id
    req_row.approved_at = now
    req_row.is_self_approved = is_self
    req_row.decided_by = current_user.id
    req_row.decided_at = now
    req_row.status = (
        CancellationStatus.COMPLETED
        if approved_dec == Decimal("0.00")
        else CancellationStatus.APPROVED_PENDING_DISBURSEMENT
    )

    await log_audit_event(
        db,
        "UPDATE",
        "cancellation_requests",
        user=current_user,
        record_id=req_row.id,
        old_data={"status": CancellationStatus.PENDING_APPROVAL.value, "proposed_refund": float(proposed_dec)},
        new_data={
            "action": "approve",
            "status": req_row.status.value,
            "proposed_refund": float(proposed_dec),
            "approved_refund": float(approved_dec),
            "is_self_approved": is_self,
            "note": clean_note,
        },
        request=request,
    )
    await db.commit()
    loaded = await _load_request_with_relations(db, req_row.id)
    return _format_request(loaded)


@router.post("/cancellation-requests/{id}/reject", response_model=CancellationRequestResponse)
async def reject_cancellation_request(
    id: int,
    data: CancellationRejectRequest,
    request: Request,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    clean_reason = (data.reason or "").strip()
    if len(clean_reason) < 5:
        raise HTTPException(status_code=400, detail="سبب رفض طلب الإلغاء إلزامي (5 أحرف على الأقل)")

    stmt = select(CancellationRequest).where(CancellationRequest.id == id).with_for_update()
    req_row = (await db.execute(stmt)).scalar_one_or_none()
    if not req_row:
        raise HTTPException(status_code=404, detail="طلب الإلغاء غير موجود")

    if req_row.status != CancellationStatus.PENDING_APPROVAL:
        raise HTTPException(status_code=400, detail="لا يمكن رفض طلب ليس في حالة انتظار الاعتماد")

    now = datetime.now(timezone.utc)
    req_row.status = CancellationStatus.REJECTED
    req_row.rejection_reason = clean_reason
    req_row.decided_by = current_user.id
    req_row.decided_at = now

    await log_audit_event(
        db,
        "UPDATE",
        "cancellation_requests",
        user=current_user,
        record_id=req_row.id,
        old_data={"status": CancellationStatus.PENDING_APPROVAL.value},
        new_data={"action": "reject", "status": CancellationStatus.REJECTED.value, "reason": clean_reason},
        request=request,
    )
    await db.commit()
    loaded = await _load_request_with_relations(db, req_row.id)
    return _format_request(loaded)


@router.post("/cancellation-requests/{id}/withdraw", response_model=CancellationRequestResponse)
async def withdraw_cancellation_request(
    id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(CancellationRequest).where(CancellationRequest.id == id).with_for_update()
    req_row = (await db.execute(stmt)).scalar_one_or_none()
    if not req_row:
        raise HTTPException(status_code=404, detail="طلب الإلغاء غير موجود")

    if req_row.requested_by != current_user.id:
        raise HTTPException(status_code=403, detail="لا يمكن سحب طلب إلغاء قدّمه مستخدم آخر")

    if req_row.status != CancellationStatus.PENDING_APPROVAL:
        raise HTTPException(status_code=400, detail="لا يمكن سحب طلب ليس في حالة انتظار الاعتماد")

    now = datetime.now(timezone.utc)
    req_row.status = CancellationStatus.WITHDRAWN
    req_row.decided_by = current_user.id
    req_row.decided_at = now

    await log_audit_event(
        db,
        "UPDATE",
        "cancellation_requests",
        user=current_user,
        record_id=req_row.id,
        old_data={"status": CancellationStatus.PENDING_APPROVAL.value},
        new_data={"action": "withdraw", "status": CancellationStatus.WITHDRAWN.value},
        request=request,
    )
    await db.commit()
    loaded = await _load_request_with_relations(db, req_row.id)
    return _format_request(loaded)


@router.post("/cancellation-requests/{id}/disburse", response_model=CancellationRequestResponse)
async def disburse_cancellation_request(
    id: int,
    data: CancellationDisburseRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(CancellationRequest).where(CancellationRequest.id == id).with_for_update()
    req_row = (await db.execute(stmt)).scalar_one_or_none()
    if not req_row:
        raise HTTPException(status_code=404, detail="طلب الإلغاء غير موجود")

    if req_row.status != CancellationStatus.APPROVED_PENDING_DISBURSEMENT:
        raise HTTPException(status_code=400, detail="تم صرف هذا الاسترداد مسبقاً أو غير مستحق")

    refund_tx = await disburse_cancellation_refund(
        db,
        req_row,
        actor=current_user,
        payment_method=data.payment_method,
        reference_number=data.reference_number,
    )

    now = datetime.now(timezone.utc)
    req_row.status = CancellationStatus.COMPLETED
    req_row.disbursed_by = current_user.id
    req_row.disbursed_at = now

    await log_audit_event(
        db,
        "UPDATE",
        "cancellation_requests",
        user=current_user,
        record_id=req_row.id,
        old_data={"status": CancellationStatus.APPROVED_PENDING_DISBURSEMENT.value},
        new_data={
            "action": "disburse",
            "status": CancellationStatus.COMPLETED.value,
            "payment_method": data.payment_method.value,
            "transaction_id": refund_tx.transaction_id,
            "shift_id": req_row.disbursement_shift_id,
        },
        request=request,
    )
    await db.commit()
    loaded = await _load_request_with_relations(db, req_row.id)
    return _format_request(loaded)


@router.post("/bookings/{id}/cancel-now", response_model=CancellationRequestResponse, status_code=status.HTTP_201_CREATED)
async def cancel_booking_now_admin(
    id: int,
    data: CancellationCancelNowCreate,
    request: Request,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    clean_reason = (data.reason or "").strip()
    if len(clean_reason) < 5:
        raise HTTPException(status_code=400, detail="سبب الإلغاء إلزامي (5 أحرف على الأقل)")

    proposed_dec = Decimal(str(data.proposed_refund)).quantize(Decimal("0.01"))
    if proposed_dec < Decimal("0.00"):
        raise HTTPException(status_code=400, detail="المبلغ المقترح للاسترداد لا يمكن أن يكون سالباً")

    approved_dec = (
        Decimal(str(data.approved_refund)).quantize(Decimal("0.01"))
        if data.approved_refund is not None
        else proposed_dec
    )
    clean_note = (data.note or "").strip() if data.note else None
    if approved_dec != proposed_dec and len(clean_note or "") < 5:
        raise HTTPException(
            status_code=400,
            detail="يجب إدخال ملاحظة مكتوبة (5 أحرف على الأقل) عند تعديل مبلغ الاسترداد",
        )

    stmt = (
        select(Booking)
        .where(Booking.id == id)
        .with_for_update()
        .options(selectinload(Booking.customer))
    )
    booking = (await db.execute(stmt)).scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="الحجز غير موجود")

    if booking.status == BookingStatus.CANCELLED:
        raise HTTPException(status_code=400, detail="الحجز ملغي مسبقاً")

    existing_open = await get_open_cancellation_request(db, booking.id)
    if existing_open:
        raise HTTPException(status_code=400, detail="يوجد طلب إلغاء مفتوح على هذا الحجز")

    prev_booking_status = booking.status.value if hasattr(booking.status, "value") else str(booking.status)
    prev_booking_paid = float(booking.paid_amount or 0)

    await execute_booking_cancellation(
        db,
        booking,
        approved_refund=approved_dec,
        reason=clean_reason,
        requested_by_id=current_user.id,
    )

    cr_num = await get_next_reference_number(db, "CR")
    await log_audit_event(
        db,
        "UPDATE",
        "bookings",
        user=current_user,
        record_id=booking.id,
        old_data={"status": prev_booking_status, "paid": prev_booking_paid},
        new_data={
            "action": "cancel",
            "status": "cancelled",
            "refund_amount": float(approved_dec),
            "cancellation_request": cr_num,
            "requested_by_id": current_user.id,
            "approved_by_id": current_user.id,
            "is_self_approved": True,
        },
        request=request,
    )
    now = datetime.now(timezone.utc)
    final_status = (
        CancellationStatus.COMPLETED
        if approved_dec == Decimal("0.00")
        else CancellationStatus.APPROVED_PENDING_DISBURSEMENT
    )
    req_row = CancellationRequest(
        request_number=cr_num,
        booking_id=booking.id,
        currency=booking.currency or "YER",
        status=final_status,
        reason=clean_reason,
        proposed_refund=proposed_dec,
        requested_by=current_user.id,
        requested_at=now,
        approved_refund=approved_dec,
        approval_note=clean_note,
        approved_by=current_user.id,
        approved_at=now,
        is_self_approved=True,
        decided_by=current_user.id,
        decided_at=now,
        created_at=now,
    )
    db.add(req_row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="يوجد طلب إلغاء مفتوح على هذا الحجز")

    await log_audit_event(
        db,
        "CREATE",
        "cancellation_requests",
        user=current_user,
        record_id=req_row.id,
        new_data={
            "action": "cancel_now",
            "request_number": cr_num,
            "booking_id": booking.id,
            "proposed_refund": float(proposed_dec),
            "approved_refund": float(approved_dec),
            "is_self_approved": True,
            "status": final_status.value,
        },
        request=request,
    )
    await db.commit()
    loaded = await _load_request_with_relations(db, req_row.id)
    return _format_request(loaded)
