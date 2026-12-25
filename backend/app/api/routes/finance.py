"""
Finance Routes — الترقية المعمارية الكاملة للمنظومة المالية
يشمل: الورديات، تخصيص السداد المتعدد العملات، القيود العكسية، حماية التزامن
"""
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user, require_accountant_or_admin
from app.core.config import office_today, to_office_time
from app.core.database import get_db
from app.models.accounting import AccountCurrency
from app.models.booking import Booking, BookingStatus
from app.models.cash_shift import CashShift, ShiftStatus
from app.models.customer import Customer
from app.models.financial import (
    EntityType,
    FinancialTransaction,
    PaymentMethod,
    TransactionType,
)
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.models.settings import Settings
from app.models.voucher_allocation import VoucherAllocation
from app.schemas.financial import (
    ExpenseCreate,
    FinancialTransactionResponse,
    LedgerEntryResponse,
    PaymentVoucherCreate,
    ReceiptVoucherCreate,
)
from app.services.accounting_service import (
    assert_period_open,
    create_journal_entry,
    get_account_by_code,
    get_cash_balance_with_lock,
    get_entity_account,
    get_entity_balance,
    get_exchange_rate_to_yer,
    get_payment_channel_account,
    init_chart_of_accounts,
)
from app.services.counter_service import get_next_reference_number
from app.services.shift_service import (
    ShiftRequiredException,
    close_shift,
    compute_shift_currency_totals,
    get_active_shift,
    open_shift,
    require_open_shift,
)
from app.utils.audit import log_audit_event

router = APIRouter(prefix="/finance", tags=["Finance"])


# ─────────────────────────────────────────────────────────────────────────────
# Pydantic Schemas (inline for simplicity)
# ─────────────────────────────────────────────────────────────────────────────

class OpenShiftRequest(BaseModel):
    starting_balance: Decimal = Field(default=Decimal("0"), ge=0, description="العهدة النقدية الافتتاحية بالريال اليمني")
    starting_balance_sar: Decimal = Field(default=Decimal("0"), ge=0, description="العهدة النقدية الافتتاحية بالريال السعودي")
    starting_balance_usd: Decimal = Field(default=Decimal("0"), ge=0, description="العهدة النقدية الافتتاحية بالدولار الأمريكي")


class CloseShiftRequest(BaseModel):
    shift_id: int
    actual_cash: Decimal = Field(ge=0, description="النقدية الفعلية بالريال اليمني عند الجرد")
    actual_cash_sar: Optional[Decimal] = Field(default=None, ge=0, description="النقدية الفعلية بالريال السعودي عند الجرد")
    actual_cash_usd: Optional[Decimal] = Field(default=None, ge=0, description="النقدية الفعلية بالدولار الأمريكي عند الجرد")
    notes: Optional[str] = None


class AllocationItem(BaseModel):
    booking_id: int
    allocated_amount: Decimal = Field(gt=0)
    # حقل اختياري للتوافق الخلفي فقط — الخادم يتجاهله ويشتق السعر من إعدادات النظام دائماً
    exchange_rate: Optional[Decimal] = Field(default=None, gt=0)


class ReceiptVoucherV2Create(BaseModel):
    """سند قبض مع دعم تعدد التخصيصات والعملات المتقاطعة"""
    entity_type: EntityType
    entity_id: int
    total_amount: Decimal = Field(gt=0)
    currency: str = "YER"
    payment_method: PaymentMethod = PaymentMethod.CASH
    reference_number: Optional[str] = None
    notes: Optional[str] = None
    transaction_date: date = Field(default_factory=office_today)
    # قائمة تخصيصات التذاكر (اختيارية — الفائض يبقى رصيد دائن)
    allocations: List[AllocationItem] = Field(default_factory=list)


class VoidVoucherRequest(BaseModel):
    void_reason: str = Field(min_length=5, description="سبب الإلغاء (إلزامي)")


# ─────────────────────────────────────────────────────────────────────────────
# 1. SHIFT MANAGEMENT
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/shifts/open", status_code=status.HTTP_201_CREATED)
async def open_cash_shift(
    data: OpenShiftRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """فتح وردية نقدية جديدة متعددة العملات — متاح للجميع (موظف/محاسب/مدير)."""
    shift = await open_shift(
        db,
        current_user.id,
        data.starting_balance,
        starting_balance_sar=data.starting_balance_sar,
        starting_balance_usd=data.starting_balance_usd,
    )
    await log_audit_event(
        db,
        "INSERT",
        "cash_shifts",
        user=current_user,
        record_id=shift.id,
        new_data={
            "shift_number": shift.shift_number,
            "starting_balance": float(shift.starting_balance),
            "starting_balance_sar": float(shift.starting_balance_sar),
            "starting_balance_usd": float(shift.starting_balance_usd),
        },
        request=request,
    )
    await db.commit()
    return {
        "message": "تم فتح الوردية بنجاح",
        "shift_id": shift.id,
        "shift_number": shift.shift_number,
        "started_at": to_office_time(shift.opened_at).isoformat(),
        "starting_balance": float(shift.starting_balance),
        "starting_balance_sar": float(shift.starting_balance_sar),
        "starting_balance_usd": float(shift.starting_balance_usd),
    }


@router.get("/shifts/active")
async def get_active_shift_status(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """جلب حالة الوردية الحالية للمستخدم شاملة أرصدة العملات الثلاث (YER, SAR, USD)."""
    shift = await get_active_shift(db, current_user.id)
    if not shift:
        return {"active": False, "shift": None}

    by_curr = await compute_shift_currency_totals(db, shift)
    yer_info = by_curr["YER"]
    opened_office = to_office_time(shift.opened_at)
    now_office = to_office_time(datetime.now(timezone.utc))
    stale = opened_office.date() < now_office.date()
    opened_hours = round(max(0.0, (now_office - opened_office).total_seconds() / 3600.0), 1)

    return {
        "active": True,
        "shift": {
            "id": shift.id,
            "shift_number": shift.shift_number,
            "opened_at": opened_office.isoformat(),
            "stale": stale,
            "opened_hours": opened_hours,
            "starting_balance": float(yer_info["starting"]),
            "total_in": float(yer_info["total_in"]),
            "total_out": float(yer_info["total_out"]),
            "refunds_out": float(yer_info["refunds_out"]),
            "main_box_funding": float(yer_info["main_box_funding"]),
            "current_system_balance": float(yer_info["expected_cash"]),
            "balances_by_currency": {
                curr: {
                    "starting": float(vals["starting"]),
                    "total_in": float(vals["total_in"]),
                    "total_out": float(vals["total_out"]),
                    "refunds_out": float(vals["refunds_out"]),
                    "main_box_funding": float(vals["main_box_funding"]),
                    "expected_cash": float(vals["expected_cash"]),
                    "ending_system": float(vals["expected_cash"]),
                    "current_system_balance": float(vals["expected_cash"]),
                }
                for curr, vals in by_curr.items()
            },
        },
    }


@router.post("/shifts/close")
async def close_cash_shift(
    data: CloseShiftRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """إغلاق الوردية وحساب الفارق لكل عملة."""
    shift = await close_shift(
        db,
        data.shift_id,
        current_user.id,
        data.actual_cash,
        data.notes,
        actual_cash_sar=data.actual_cash_sar,
        actual_cash_usd=data.actual_cash_usd,
    )
    by_curr = await compute_shift_currency_totals(db, shift)
    await log_audit_event(
        db,
        "UPDATE",
        "cash_shifts",
        user=current_user,
        record_id=shift.id,
        new_data={
            "status": "closed",
            "difference": float(shift.difference or 0),
            "difference_sar": float(shift.difference_sar or 0),
            "difference_usd": float(shift.difference_usd or 0),
        },
        request=request,
    )
    await db.commit()
    return {
        "message": "تم إغلاق الوردية بنجاح",
        "shift_number": shift.shift_number,
        "starting_balance": float(shift.starting_balance),
        "ending_balance_system": float(shift.ending_balance_system),
        "ending_balance_actual": float(shift.ending_balance_actual),
        "difference": float(shift.difference),
        "balances_by_currency": {
            "YER": {
                "starting": float(shift.starting_balance),
                "total_in": float(by_curr["YER"]["total_in"]),
                "total_out": float(by_curr["YER"]["total_out"]),
                "refunds_out": float(by_curr["YER"]["refunds_out"]),
                "main_box_funding": float(by_curr["YER"]["main_box_funding"]),
                "expected_cash": float(by_curr["YER"]["expected_cash"]),
                "ending_system": float(shift.ending_balance_system),
                "ending_actual": float(shift.ending_balance_actual),
                "difference": float(shift.difference),
            },
            "SAR": {
                "starting": float(shift.starting_balance_sar),
                "total_in": float(by_curr["SAR"]["total_in"]),
                "total_out": float(by_curr["SAR"]["total_out"]),
                "refunds_out": float(by_curr["SAR"]["refunds_out"]),
                "main_box_funding": float(by_curr["SAR"]["main_box_funding"]),
                "expected_cash": float(by_curr["SAR"]["expected_cash"]),
                "ending_system": float(shift.ending_balance_system_sar or 0),
                "ending_actual": float(shift.ending_balance_actual_sar or 0),
                "difference": float(shift.difference_sar or 0),
            },
            "USD": {
                "starting": float(shift.starting_balance_usd),
                "total_in": float(by_curr["USD"]["total_in"]),
                "total_out": float(by_curr["USD"]["total_out"]),
                "refunds_out": float(by_curr["USD"]["refunds_out"]),
                "main_box_funding": float(by_curr["USD"]["main_box_funding"]),
                "expected_cash": float(by_curr["USD"]["expected_cash"]),
                "ending_system": float(shift.ending_balance_system_usd or 0),
                "ending_actual": float(shift.ending_balance_actual_usd or 0),
                "difference": float(shift.difference_usd or 0),
            },
        },
        "closed_at": to_office_time(shift.closed_at).isoformat(),
    }


@router.get("/shifts/history")
async def list_shifts(
    limit: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    """قائمة الورديات السابقة (محاسب/مدير فقط)."""
    stmt = select(CashShift).order_by(desc(CashShift.opened_at)).limit(limit)
    res = await db.execute(stmt)
    shifts = res.scalars().all()
    return [
        {
            "id": s.id,
            "shift_number": s.shift_number,
            "user_id": s.user_id,
            "status": s.status.value,
            "opened_at": to_office_time(s.opened_at).isoformat(),
            "closed_at": to_office_time(s.closed_at).isoformat() if s.closed_at else None,
            "starting_balance": float(s.starting_balance),
            "starting_balance_sar": float(s.starting_balance_sar or 0),
            "starting_balance_usd": float(s.starting_balance_usd or 0),
            "ending_balance_system": float(s.ending_balance_system) if s.ending_balance_system is not None else None,
            "ending_balance_system_sar": float(s.ending_balance_system_sar) if s.ending_balance_system_sar is not None else None,
            "ending_balance_system_usd": float(s.ending_balance_system_usd) if s.ending_balance_system_usd is not None else None,
            "ending_balance_actual": float(s.ending_balance_actual) if s.ending_balance_actual is not None else None,
            "ending_balance_actual_sar": float(s.ending_balance_actual_sar) if s.ending_balance_actual_sar is not None else None,
            "ending_balance_actual_usd": float(s.ending_balance_actual_usd) if s.ending_balance_actual_usd is not None else None,
            "difference": float(s.difference) if s.difference is not None else None,
            "difference_sar": float(s.difference_sar) if s.difference_sar is not None else None,
            "difference_usd": float(s.difference_usd) if s.difference_usd is not None else None,
        }
        for s in shifts
    ]


@router.get("/shifts/{shift_id}/summary")
async def get_shift_summary(
    shift_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """ملخص الوردية المفتوحة أو المغلقة (لصاحب الوردية أو المحاسب/المدير فقط)."""
    shift = (
        await db.execute(
            select(CashShift)
            .where(CashShift.id == shift_id)
            .options(selectinload(CashShift.user))
        )
    ).scalar_one_or_none()
    if not shift:
        raise HTTPException(status_code=404, detail="الوردية غير موجودة")

    if shift.user_id != current_user.id and current_user.role not in (UserRole.ADMIN, UserRole.ACCOUNTANT):
        raise HTTPException(status_code=403, detail="غير مصرح لك بعرض ملخص وردية موظف آخر")

    by_curr = await compute_shift_currency_totals(db, shift)
    actual_map = {
        "YER": float(shift.ending_balance_actual) if shift.ending_balance_actual is not None else None,
        "SAR": float(shift.ending_balance_actual_sar) if shift.ending_balance_actual_sar is not None else None,
        "USD": float(shift.ending_balance_actual_usd) if shift.ending_balance_actual_usd is not None else None,
    }
    diff_map = {
        "YER": float(shift.difference) if shift.difference is not None else None,
        "SAR": float(shift.difference_sar) if shift.difference_sar is not None else None,
        "USD": float(shift.difference_usd) if shift.difference_usd is not None else None,
    }

    tx_rows = (
        await db.execute(
            select(FinancialTransaction, Booking.status)
            .outerjoin(Booking, Booking.id == FinancialTransaction.booking_id)
            .where(
                FinancialTransaction.shift_id == shift.id,
                FinancialTransaction.is_void == False,
            )
            .order_by(desc(FinancialTransaction.created_at), desc(FinancialTransaction.id))
        )
    ).all()

    counts_by_type = {"receipt": 0, "payment": 0, "expense": 0, "refund": 0}
    tx_list = []
    for tx, b_status in tx_rows:
        if tx.type == TransactionType.PAYMENT_IN:
            tx_kind = "receipt"
        elif tx.type == TransactionType.EXPENSE:
            tx_kind = "expense"
        elif tx.type == TransactionType.PAYMENT_OUT and b_status == BookingStatus.CANCELLED:
            tx_kind = "refund"
        else:
            tx_kind = "payment"
        counts_by_type[tx_kind] += 1
        tx_list.append(
            {
                "transaction_id": tx.transaction_id,
                "type": tx_kind,
                "raw_type": tx.type.value,
                "amount": float(tx.amount),
                "currency": tx.currency,
                "payment_method": tx.payment_method.value,
                "created_at": to_office_time(tx.created_at).isoformat(),
            }
        )

    return {
        "shift": {
            "id": shift.id,
            "shift_number": shift.shift_number,
            "user_id": shift.user_id,
            "user_name": shift.user.full_name if shift.user else None,
            "status": shift.status.value,
            "opened_at": to_office_time(shift.opened_at).isoformat(),
            "closed_at": to_office_time(shift.closed_at).isoformat() if shift.closed_at else None,
            "closing_notes": shift.closing_notes,
        },
        "balances_by_currency": {
            curr: {
                "starting": float(vals["starting"]),
                "total_in": float(vals["total_in"]),
                "total_out": float(vals["total_out"]),
                "refunds_out": float(vals["refunds_out"]),
                "main_box_funding": float(vals["main_box_funding"]),
                "ending_system": float(vals["expected_cash"]),
                "expected_cash": float(vals["expected_cash"]),
                "ending_actual": actual_map[curr],
                "difference": diff_map[curr],
            }
            for curr, vals in by_curr.items()
        },
        "counts_by_type": counts_by_type,
        "transactions": tx_list,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2. RECEIPT VOUCHER — Multi-Allocation + Cross-Currency
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/receipt-voucher", status_code=status.HTTP_201_CREATED)
async def create_receipt_voucher(
    data: ReceiptVoucherCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """سند قبض بسيط (متوافق مع الـ API القديم)."""
    shift = await require_open_shift(db, current_user.id)
    shift_id = shift.id

    await init_chart_of_accounts(db)
    ref_num = await get_next_reference_number(db, "RC")

    entity_name = ""
    if data.entity_type == EntityType.CUSTOMER:
        customer = (await db.execute(select(Customer).where(Customer.id == data.entity_id))).scalar_one_or_none()
        if not customer:
            raise HTTPException(status_code=404, detail="العميل غير موجود")
        entity_name = customer.name
    elif data.entity_type == EntityType.SUPPLIER:
        supplier = (await db.execute(select(Supplier).where(Supplier.id == data.entity_id))).scalar_one_or_none()
        if not supplier:
            raise HTTPException(status_code=404, detail="المورد غير موجود")
        entity_name = supplier.name

    if data.booking_id:
        booking = (await db.execute(select(Booking).where(Booking.id == data.booking_id))).scalar_one_or_none()
        if booking:
            if data.amount > booking.remaining_amount:
                raise HTTPException(status_code=400,
                    detail=f"المبلغ ({data.amount}) أكبر من المتبقي على الحجز ({booking.remaining_amount})")
            booking.paid_amount += data.amount
            booking.remaining_amount -= data.amount
            if booking.status == BookingStatus.PENDING and booking.paid_amount > 0:
                booking.status = BookingStatus.CONFIRMED

    tx = FinancialTransaction(
        transaction_id=ref_num, type=TransactionType.PAYMENT_IN,
        entity_type=data.entity_type, entity_id=data.entity_id,
        amount=data.amount, currency=data.currency,
        payment_method=data.payment_method, reference_number=data.reference_number,
        notes=data.notes, transaction_date=data.transaction_date,
        booking_id=data.booking_id, created_by=current_user.id, shift_id=shift_id,
    )
    db.add(tx)

    je_ref = await get_next_reference_number(db, "JE")
    cash_acc = await get_payment_channel_account(db, data.payment_method, data.currency)
    if data.entity_type == EntityType.CUSTOMER:
        entity_acc = await get_entity_account(db, "customer", data.entity_id, data.currency, entity_name)
    else:
        entity_acc = await get_entity_account(db, "supplier", data.entity_id, data.currency, entity_name)

    await create_journal_entry(session=db, entry_number=je_ref, reference_type="RECEIPT",
        reference_id=ref_num, currency=data.currency,
        description=f"سند قبض {ref_num} من {entity_name}",
        lines_data=[
            {"account_id": cash_acc.id, "debit": data.amount, "credit": Decimal("0.0000")},
            {"account_id": entity_acc.id, "debit": Decimal("0.0000"), "credit": data.amount},
        ],
        entry_date=data.transaction_date)

    if data.entity_type == EntityType.CUSTOMER:
        customer.balance = await get_entity_balance(db, "customer", customer.id)
    elif data.entity_type == EntityType.SUPPLIER:
        supplier.balance = await get_entity_balance(db, "supplier", supplier.id)

    await log_audit_event(db, "INSERT", "financial_transactions", user=current_user,
        new_data={"transaction_id": ref_num, "type": "payment_in", "amount": float(data.amount)}, request=request)
    await db.commit()
    return {"message": "تم إنشاء سند القبض بنجاح", "transaction_id": ref_num}


@router.post("/receipt-voucher/v2", status_code=status.HTTP_201_CREATED)
async def create_receipt_voucher_v2(
    data: ReceiptVoucherV2Create,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    سند قبض متقدم مع:
    - تخصيص متعدد للتذاكر
    - دعم تسوية العملات المتقاطعة
    - فروق صرف تلقائية لحساب 4901/5901-YER
    - ربط الوردية النقدية
    """
    shift = await require_open_shift(db, current_user.id)
    shift_id = shift.id

    await init_chart_of_accounts(db)

    # ─── Validate totals ───────────────────────────────────────────────────
    total_allocated = sum(a.allocated_amount for a in data.allocations)
    if total_allocated > data.total_amount + Decimal("0.01"):
        raise HTTPException(status_code=400,
            detail=f"إجمالي التخصيصات ({total_allocated}) أكبر من مبلغ السند ({data.total_amount})")

    # ─── Entity Resolution ────────────────────────────────────────────────
    entity_name = ""
    customer = supplier = None
    if data.entity_type == EntityType.CUSTOMER:
        customer = (await db.execute(select(Customer).where(Customer.id == data.entity_id).with_for_update())).scalar_one_or_none()
        if not customer:
            raise HTTPException(status_code=404, detail="العميل غير موجود")
        entity_name = customer.name
    elif data.entity_type == EntityType.SUPPLIER:
        supplier = (await db.execute(select(Supplier).where(Supplier.id == data.entity_id))).scalar_one_or_none()
        if not supplier:
            raise HTTPException(status_code=404, detail="المورد غير موجود")
        entity_name = supplier.name

    ref_num = await get_next_reference_number(db, "RC")

    # ─── Create FinancialTransaction ─────────────────────────────────────
    tx = FinancialTransaction(
        transaction_id=ref_num, type=TransactionType.PAYMENT_IN,
        entity_type=data.entity_type, entity_id=data.entity_id,
        amount=data.total_amount, currency=data.currency,
        payment_method=data.payment_method, reference_number=data.reference_number,
        notes=data.notes, transaction_date=data.transaction_date,
        created_by=current_user.id, shift_id=shift_id,
    )
    db.add(tx)
    await db.flush()

    # ─── Process Allocations ─────────────────────────────────────────────
    je_lines = []
    cash_acc = await get_payment_channel_account(db, data.payment_method, data.currency)
    voucher_rate_to_yer = await get_exchange_rate_to_yer(db, data.currency)
    cash_debit_base = (data.total_amount * voucher_rate_to_yer).quantize(Decimal("0.0001"))
    
    je_lines.append({
        "account_id": cash_acc.id, 
        "debit": data.total_amount, 
        "credit": Decimal("0.0000"),
        "debit_base": cash_debit_base,
        "credit_base": Decimal("0.0000")
    })

    total_credit_base = Decimal("0.0000")
    alloc_desc_parts: List[str] = []

    seen_booking_ids = set()
    for alloc_item in data.allocations:
        if alloc_item.booking_id in seen_booking_ids:
            raise HTTPException(status_code=400, detail="لا يمكن تكرار الحجز نفسه في تخصيصات السند")
        seen_booking_ids.add(alloc_item.booking_id)

    bookings_by_id = {}
    if data.allocations:
        req_ids = sorted(seen_booking_ids)
        b_res = await db.execute(
            select(Booking).where(Booking.id.in_(req_ids)).order_by(Booking.id.asc()).with_for_update()
        )
        bookings_by_id = {b.id: b for b in b_res.scalars().all()}

    for alloc_item in data.allocations:
        booking = bookings_by_id.get(alloc_item.booking_id)
        if not booking:
            raise HTTPException(status_code=404, detail=f"الحجز #{alloc_item.booking_id} غير موجود")
        if data.entity_type == EntityType.CUSTOMER and booking.customer_id != data.entity_id:
            raise HTTPException(status_code=400, detail=f"الحجز #{booking.ticket_number} لا يخص العميل المحدد في السند")
        if data.entity_type == EntityType.SUPPLIER and booking.supplier_id != data.entity_id:
            raise HTTPException(status_code=400, detail=f"الحجز #{booking.ticket_number} لا يخص المورد المحدد في السند")

        booking_currency = (booking.currency or "YER").upper()
        voucher_currency = data.currency.upper()
        alloc_amt_2d = Decimal(str(alloc_item.allocated_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        # اشتقاق سعر الصرف من إعدادات النظام على الخادم دائماً (حساب التحويل بدقة كاملة لتجنب أخطاء التقريب في المبالغ الكبيرة)
        if voucher_currency == booking_currency:
            rate = Decimal("1.000000")
            allocated_in_booking_curr = alloc_amt_2d
        else:
            booking_rate_to_yer = await get_exchange_rate_to_yer(db, booking_currency)
            rate = (voucher_rate_to_yer / booking_rate_to_yer).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
            allocated_in_booking_curr = (
                alloc_amt_2d * voucher_rate_to_yer / booking_rate_to_yer
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        rem_2d = Decimal(str(booking.remaining_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        # التحقق من عدم تجاوز المتبقي (مع معالجة فروق أجزاء السنت <= 0.05)
        if allocated_in_booking_curr > rem_2d + Decimal("0.05"):
            raise HTTPException(status_code=400,
                detail=f"الحجز #{booking.ticket_number}: المبلغ المخصص ({allocated_in_booking_curr} {booking_currency}) "
                       f"يتجاوز المتبقي ({rem_2d} {booking_currency})")
        if allocated_in_booking_curr > rem_2d:
            allocated_in_booking_curr = rem_2d

        # تحديث الحجز بخانتين عشريتين
        booking.paid_amount = (Decimal(str(booking.paid_amount)) + allocated_in_booking_curr).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        booking.remaining_amount = max(
            Decimal("0.00"),
            (rem_2d - allocated_in_booking_curr).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        )
        if booking.status == BookingStatus.PENDING and booking.paid_amount > Decimal("0.00"):
            booking.status = BookingStatus.CONFIRMED

        # تسجيل التخصيص
        alloc = VoucherAllocation(
            voucher_id=tx.id,
            booking_id=booking.id,
            allocated_amount=alloc_amt_2d,
            target_currency=AccountCurrency(booking_currency),
            exchange_rate=rate,
            allocated_in_booking_currency=allocated_in_booking_curr,
        )
        db.add(alloc)

        if data.currency.upper() != booking_currency:
            rate_str = f"{rate:.2f}" if rate >= Decimal("1") else f"{rate:.6f}"
            alloc_desc_parts.append(
                f"حجز {booking.ticket_number}: {alloc_amt_2d:.2f} {data.currency.upper()} × {rate_str} = {allocated_in_booking_curr:.2f} {booking_currency}"
            )
        else:
            alloc_desc_parts.append(
                f"حجز {booking.ticket_number}: {allocated_in_booking_curr} {booking_currency}"
            )

        # قيد دائن لحساب العميل بعملة الحجز
        cust_acc = await get_entity_account(db, "customer" if data.entity_type == EntityType.CUSTOMER else "supplier",
                                            data.entity_id, booking_currency, entity_name)
        booking_rate_to_yer = await get_exchange_rate_to_yer(db, booking_currency)
        credit_base = (allocated_in_booking_curr * booking_rate_to_yer).quantize(Decimal("0.0001"))
        total_credit_base += credit_base
        je_lines.append({
            "account_id": cust_acc.id,
            "debit": Decimal("0.0000"),
            "credit": allocated_in_booking_curr,
            "debit_base": Decimal("0.0000"),
            "credit_base": credit_base,
        })

    # الفائض (تحت الحساب) يُقيَّد للحساب العام بخانتين عشريتين
    unallocated = (Decimal(str(data.total_amount)) - Decimal(str(total_allocated))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    if unallocated > Decimal("0.00"):
        general_cust_acc = await get_entity_account(
            db, "customer" if data.entity_type == EntityType.CUSTOMER else "supplier",
            data.entity_id, data.currency, entity_name)
        unallocated_credit_base = (unallocated * voucher_rate_to_yer).quantize(Decimal("0.0001"))
        total_credit_base += unallocated_credit_base
        je_lines.append({
            "account_id": general_cust_acc.id,
            "debit": Decimal("0.0000"),
            "credit": unallocated,
            "debit_base": Decimal("0.0000"),
            "credit_base": unallocated_credit_base
        })
        alloc_desc_parts.append(f"فائض دائن تحت الحساب: {unallocated} {data.currency.upper()}")

    # ترحيل فروق الصرف والتقريب تلقائياً لحسابي 4901-YER (أرباح) أو 5901-YER (فروقات/خسائر)
    fx_diff = (cash_debit_base - total_credit_base).quantize(Decimal("0.0001"))
    if abs(fx_diff) > Decimal("0.0000"):
        fx_local = (abs(fx_diff) / voucher_rate_to_yer).quantize(Decimal("0.0001"))
        if fx_local == Decimal("0.0000"):
            fx_local = Decimal("0.0001")
        if fx_diff > Decimal("0.0000"):
            fx_acc = await get_account_by_code(db, "4901-YER")
            je_lines.append({
                "account_id": fx_acc.id,
                "debit": Decimal("0.0000"),
                "credit": fx_local,
                "debit_base": Decimal("0.0000"),
                "credit_base": fx_diff
            })
        else:
            fx_acc = await get_account_by_code(db, "5901-YER")
            je_lines.append({
                "account_id": fx_acc.id,
                "debit": fx_local,
                "credit": Decimal("0.0000"),
                "debit_base": abs(fx_diff),
                "credit_base": Decimal("0.0000")
            })

    # ─── Create Balanced Journal Entry ───────────────────────────────────
    je_ref = await get_next_reference_number(db, "JE")
    details_suffix = f" ({' | '.join(alloc_desc_parts)})" if alloc_desc_parts else ""
    await create_journal_entry(
        session=db, entry_number=je_ref, reference_type="RECEIPT",
        reference_id=ref_num, currency=data.currency,
        description=f"سند قبض {ref_num} من {entity_name}{details_suffix}",
        lines_data=je_lines,
        entry_date=data.transaction_date,
    )

    # تحديث رصيد الكيان
    if customer:
        customer.balance = await get_entity_balance(db, "customer", customer.id)
    if supplier:
        supplier.balance = await get_entity_balance(db, "supplier", supplier.id)

    await log_audit_event(db, "INSERT", "financial_transactions", user=current_user,
        new_data={"transaction_id": ref_num, "type": "payment_in",
                  "amount": float(data.total_amount), "allocations": len(data.allocations)}, request=request)
    await db.commit()

    return {
        "message": "تم إنشاء سند القبض بنجاح مع التخصيصات",
        "transaction_id": ref_num,
        "je_reference": je_ref,
        "allocations_count": len(data.allocations),
        "unallocated_balance": float(unallocated),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. PAYMENT VOUCHER — Pessimistic Lock + Insufficient Funds
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/payment-voucher", status_code=status.HTTP_201_CREATED)
async def create_payment_voucher(
    data: PaymentVoucherCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """سند صرف مع حماية تشاؤمية من العجز النقدي."""
    shift = await require_open_shift(db, current_user.id)
    shift_id = shift.id

    await init_chart_of_accounts(db)

    # ─── Concurrency Guard: Lock cash account and check balance ──────────
    if data.payment_method == PaymentMethod.CASH:
        current_balance = await get_cash_balance_with_lock(db, data.currency)
        if current_balance - Decimal(str(data.amount)) < Decimal("0.0000"):
            raise HTTPException(status_code=400,
                detail=f"رصيد الصندوق ({float(current_balance)} {data.currency}) "
                       f"غير كافٍ لتنفيذ الصرف ({float(data.amount)} {data.currency}). "
                       "تم رفض العملية لمنع العجز النقدي.")

    ref_num = await get_next_reference_number(db, "PY")

    supplier = customer = None
    entity_name = ""
    if data.entity_type == EntityType.SUPPLIER:
        supplier = (await db.execute(select(Supplier).where(Supplier.id == data.entity_id))).scalar_one_or_none()
        if not supplier:
            raise HTTPException(status_code=404, detail="المورد غير موجود")
        entity_name = supplier.name
    elif data.entity_type == EntityType.CUSTOMER:
        customer = (await db.execute(select(Customer).where(Customer.id == data.entity_id))).scalar_one_or_none()
        if not customer:
            raise HTTPException(status_code=404, detail="العميل غير موجود")
        entity_name = customer.name

    tx = FinancialTransaction(
        transaction_id=ref_num, type=TransactionType.PAYMENT_OUT,
        entity_type=data.entity_type, entity_id=data.entity_id,
        amount=data.amount, currency=data.currency,
        payment_method=data.payment_method, reference_number=data.reference_number,
        notes=data.notes, transaction_date=data.transaction_date,
        booking_id=data.booking_id, created_by=current_user.id, shift_id=shift_id,
    )
    db.add(tx)

    je_ref = await get_next_reference_number(db, "JE")
    cash_acc = await get_payment_channel_account(db, data.payment_method, data.currency)
    if supplier:
        entity_acc = await get_entity_account(db, "supplier", data.entity_id, data.currency, entity_name)
    else:
        entity_acc = await get_entity_account(db, "customer", data.entity_id, data.currency, entity_name)

    await create_journal_entry(session=db, entry_number=je_ref, reference_type="PAYMENT",
        reference_id=ref_num, currency=data.currency,
        description=f"سند صرف {ref_num} إلى {entity_name}",
        lines_data=[
            {"account_id": entity_acc.id, "debit": data.amount, "credit": Decimal("0.0000")},
            {"account_id": cash_acc.id, "debit": Decimal("0.0000"), "credit": data.amount},
        ],
        entry_date=data.transaction_date)

    if supplier:
        supplier.balance = await get_entity_balance(db, "supplier", supplier.id)
    elif customer:
        customer.balance = await get_entity_balance(db, "customer", customer.id)

    await log_audit_event(db, "INSERT", "financial_transactions", user=current_user,
        new_data={"transaction_id": ref_num, "type": "payment_out", "amount": float(data.amount)}, request=request)
    await db.commit()
    return {"message": "تم إنشاء سند الصرف بنجاح", "transaction_id": ref_num}


# ─────────────────────────────────────────────────────────────────────────────
# 4. EXPENSE
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/expense", status_code=status.HTTP_201_CREATED)
async def create_expense(
    data: ExpenseCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    shift = await require_open_shift(db, current_user.id)
    shift_id = shift.id

    await init_chart_of_accounts(db)
    ref_num = await get_next_reference_number(db, "EX")

    # Concurrency guard for cash expenses
    if data.payment_method == PaymentMethod.CASH:
        current_balance = await get_cash_balance_with_lock(db, data.currency)
        if current_balance - Decimal(str(data.amount)) < Decimal("0.0000"):
            raise HTTPException(status_code=400,
                detail=f"رصيد الصندوق ({float(current_balance)} {data.currency}) غير كافٍ للمصروف.")

    tx = FinancialTransaction(
        transaction_id=ref_num, type=TransactionType.EXPENSE,
        entity_type=EntityType.NONE, entity_id=None,
        amount=data.amount, currency=data.currency,
        payment_method=data.payment_method, reference_number=data.reference_number,
        expense_type=data.expense_type, notes=data.notes,
        transaction_date=data.transaction_date, created_by=current_user.id,
        shift_id=shift_id,
    )
    db.add(tx)

    je_ref = await get_next_reference_number(db, "JE")
    cash_acc = await get_payment_channel_account(db, data.payment_method, data.currency)
    exp_acc = await get_account_by_code(db, f"5201-{data.currency}")

    await create_journal_entry(session=db, entry_number=je_ref, reference_type="EXPENSE",
        reference_id=ref_num, currency=data.currency,
        description=f"مصروف {ref_num} ({data.expense_type})",
        lines_data=[
            {"account_id": exp_acc.id, "debit": data.amount, "credit": Decimal("0.0000")},
            {"account_id": cash_acc.id, "debit": Decimal("0.0000"), "credit": data.amount},
        ],
        entry_date=data.transaction_date)

    await log_audit_event(db, "INSERT", "financial_transactions", user=current_user,
        new_data={"transaction_id": ref_num, "type": "expense", "amount": float(data.amount)}, request=request)
    await db.commit()
    return {"message": "تم تسجيل المصروف بنجاح", "transaction_id": ref_num}


# ─────────────────────────────────────────────────────────────────────────────
# 5. VOID VOUCHER — Mirror Reversal Journal Entry
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/vouchers/{voucher_id}/void", status_code=status.HTTP_200_OK)
async def void_voucher(
    voucher_id: int,
    data: VoidVoucherRequest,
    request: Request,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    إلغاء سند مالي مع توليد قيد عكسي متطابق (Mirror Reversal JE).
    المتطلبات:
      - المستخدم: محاسب أو مدير فقط
      - سبب الإلغاء إلزامي
      - السند يجب ألا يكون ملغى مسبقاً
    """
    from sqlalchemy.orm import selectinload
    from app.models.accounting import JournalEntry, JournalEntryLine, Account

    # جلب السند مع التخصيصات
    stmt = (select(FinancialTransaction)
            .where(FinancialTransaction.id == voucher_id)
            .options(selectinload(FinancialTransaction.allocations)))
    res = await db.execute(stmt)
    voucher = res.scalar_one_or_none()

    if not voucher:
        raise HTTPException(status_code=404, detail="السند غير موجود")
    if voucher.is_void:
        raise HTTPException(status_code=400,
            detail=f"السند {voucher.transaction_id} ملغى مسبقاً في {voucher.voided_at}")

    await assert_period_open(db, voucher.transaction_date)

    # ─── Reverse Booking Allocations ────────────────────────────────────
    for alloc in voucher.allocations:
        if alloc.booking_id:
            booking = await db.get(Booking, alloc.booking_id)
            if booking:
                if booking.status == BookingStatus.CANCELLED:
                    raise HTTPException(
                        status_code=400,
                        detail="لا يمكن إلغاء سند مرتبط بحجز ملغي؛ تمت تسوية المبالغ ضمن قيد إلغاء الحجز",
                    )
                amt = Decimal(str(alloc.allocated_in_booking_currency)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                booking.paid_amount = max(
                    Decimal("0.00"),
                    (Decimal(str(booking.paid_amount)) - amt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                )
                booking.remaining_amount = (
                    Decimal(str(booking.remaining_amount)) + amt
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if booking.paid_amount == Decimal("0.00") and booking.status == BookingStatus.CONFIRMED:
                    booking.status = BookingStatus.PENDING

    # If simple (no allocations) booking link
    if not voucher.allocations and voucher.booking_id:
        booking = await db.get(Booking, voucher.booking_id)
        if booking:
            if booking.status == BookingStatus.CANCELLED:
                raise HTTPException(
                    status_code=400,
                    detail="لا يمكن إلغاء سند مرتبط بحجز ملغي؛ تمت تسوية المبالغ ضمن قيد إلغاء الحجز",
                )
            amt = Decimal(str(voucher.amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            booking.paid_amount = max(
                Decimal("0.00"),
                (Decimal(str(booking.paid_amount)) - amt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            )
            booking.remaining_amount = (
                Decimal(str(booking.remaining_amount)) + amt
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if booking.paid_amount == Decimal("0.00") and booking.status == BookingStatus.CONFIRMED:
                booking.status = BookingStatus.PENDING

    # ─── Find Original JE ───────────────────────────────────────────────
    orig_je_stmt = (select(JournalEntry)
                    .where(JournalEntry.reference_id == voucher.transaction_id)
                    .options(selectinload(JournalEntry.lines).selectinload(JournalEntryLine.account)))
    orig_je_res = await db.execute(orig_je_stmt)
    original_je = orig_je_res.scalar_one_or_none()

    # ─── Generate Mirror Reversal JE ────────────────────────────────────
    rev_je_number = f"{original_je.entry_number}-REV" if original_je else f"JE-VOID-{voucher_id}"

    reversal_lines = []
    if original_je:
        for line in original_je.lines:
            # Swap debit ↔ credit
            reversal_lines.append({
                "account_id": line.account_id,
                "debit": line.credit,
                "credit": line.debit,
                "debit_base": line.credit_base,
                "credit_base": line.debit_base,
            })
    else:
        # Fallback: simple 2-line reversal
        cash_acc = await get_payment_channel_account(db, voucher.payment_method, voucher.currency)
        entity_acc = await get_entity_account(
            db, "customer" if voucher.entity_type == EntityType.CUSTOMER else "supplier",
            voucher.entity_id, voucher.currency)
        if voucher.type == TransactionType.PAYMENT_IN:
            reversal_lines = [
                {"account_id": entity_acc.id, "debit": voucher.amount, "credit": Decimal("0.0000")},
                {"account_id": cash_acc.id, "debit": Decimal("0.0000"), "credit": voucher.amount},
            ]
        else:
            reversal_lines = [
                {"account_id": cash_acc.id, "debit": voucher.amount, "credit": Decimal("0.0000")},
                {"account_id": entity_acc.id, "debit": Decimal("0.0000"), "credit": voucher.amount},
            ]

    cash_out_by_currency: dict[str, Decimal] = {}
    for line in reversal_lines:
        acc = await db.get(Account, line["account_id"])
        if acc and acc.code.startswith("1101-"):
            curr_code = acc.code.split("-", 1)[1]
            net_out = Decimal(str(line.get("credit", 0))) - Decimal(str(line.get("debit", 0)))
            cash_out_by_currency[curr_code] = cash_out_by_currency.get(curr_code, Decimal("0.0000")) + net_out

    for curr_code, net_out in cash_out_by_currency.items():
        if net_out > Decimal("0.0000"):
            current_cash_balance = await get_cash_balance_with_lock(db, curr_code)
            if net_out > current_cash_balance:
                raise HTTPException(
                    status_code=400,
                    detail=f"رصيد الصندوق النقدي لا يكفي لإلغاء السند {voucher.transaction_id}",
                )

    await create_journal_entry(
        session=db, entry_number=rev_je_number, reference_type="VOID",
        reference_id=voucher.transaction_id, currency=voucher.currency,
        description=f"قيد عكسي لإلغاء سند {voucher.transaction_id} — السبب: {data.void_reason}",
        lines_data=reversal_lines,
    )

    # ─── Mark Voucher as Void ───────────────────────────────────────────
    voucher.is_void = True
    voucher.voided_at = datetime.now(timezone.utc)
    voucher.voided_by_id = current_user.id
    voucher.void_reason = data.void_reason
    voucher.reversal_je_number = rev_je_number

    # Update entity balance
    if voucher.entity_id:
        if voucher.entity_type == EntityType.CUSTOMER:
            cust = await db.get(Customer, voucher.entity_id)
            if cust:
                cust.balance = await get_entity_balance(db, "customer", cust.id)
        elif voucher.entity_type == EntityType.SUPPLIER:
            supp = await db.get(Supplier, voucher.entity_id)
            if supp:
                supp.balance = await get_entity_balance(db, "supplier", supp.id)

    await log_audit_event(db, "UPDATE", "financial_transactions", user=current_user,
        record_id=voucher.id,
        new_data={"is_void": True, "reversal_je": rev_je_number, "void_reason": data.void_reason},
        request=request)
    await db.commit()

    return {
        "message": f"تم إلغاء السند {voucher.transaction_id} بنجاح",
        "transaction_id": voucher.transaction_id,
        "reversal_je": rev_je_number,
        "voided_at": to_office_time(voucher.voided_at).isoformat(),
    }



# ─────────────────────────────────────────────────────────────────────────────
# 5. VOUCHER SEARCH — البحث في السندات المالية
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/search")
async def search_vouchers(
    q: str = Query(..., min_length=1, description="رقم السند (RC-XXXX أو PY-XXXX) أو جزء منه"),
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    البحث في السندات المالية بالرقم المرجعي.
    يدعم: RC- (سندات قبض) و PY- (سندات صرف).
    """
    from sqlalchemy.orm import selectinload as sil
    term = f"%{q.strip()}%"
    stmt = (
        select(FinancialTransaction)
        .where(FinancialTransaction.transaction_id.ilike(term))
        .options(sil(FinancialTransaction.allocations))
        .order_by(desc(FinancialTransaction.transaction_date))
        .limit(20)
    )
    res = await db.execute(stmt)
    txs = res.scalars().all()

    results = []
    for t in txs:
        entity_name = None
        entity_phone = None
        if t.entity_type == EntityType.CUSTOMER:
            c = await db.get(Customer, t.entity_id)
            if c:
                entity_name = c.name
                entity_phone = c.phone_number
        elif t.entity_type == EntityType.SUPPLIER:
            s = await db.get(Supplier, t.entity_id)
            if s:
                entity_name = s.name
                entity_phone = getattr(s, "phone_number", None)

        allocations_data = []
        for alloc in getattr(t, "allocations", []):
            allocations_data.append({
                "booking_id": alloc.booking_id,
                "allocated_amount": float(alloc.allocated_amount),
                "target_currency": alloc.target_currency.value if hasattr(alloc.target_currency, "value") else alloc.target_currency,
                "exchange_rate": float(alloc.exchange_rate),
                "allocated_in_booking_currency": float(alloc.allocated_in_booking_currency),
            })

        results.append({
            "id": t.id,
            "transaction_id": t.transaction_id,
            "type": t.type.value if hasattr(t.type, "value") else t.type,
            "entity_type": t.entity_type.value if hasattr(t.entity_type, "value") else t.entity_type,
            "entity_id": t.entity_id,
            "entity_name": entity_name,
            "entity_phone": entity_phone,
            "amount": float(t.amount),
            "currency": t.currency,
            "payment_method": t.payment_method.value if hasattr(t.payment_method, "value") else t.payment_method,
            "notes": t.notes,
            "transaction_date": t.transaction_date.isoformat() if t.transaction_date else None,
            "is_void": getattr(t, "is_void", False),
            "void_reason": getattr(t, "void_reason", None),
            "shift_id": t.shift_id,
            "allocations": allocations_data,
        })

    return {"items": results, "total": len(results)}


@router.get("/voucher/{voucher_id}/print")
async def print_voucher(
    voucher_id: int,
    mode: str = Query("thermal", pattern="^(thermal|a4)$"),
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    """طباعة سند مالي (قبض/صرف) بصيغة HTML."""
    from sqlalchemy.orm import selectinload as sil
    from fastapi.responses import HTMLResponse

    stmt = (
        select(FinancialTransaction)
        .where(FinancialTransaction.id == voucher_id)
        .options(sil(FinancialTransaction.allocations).selectinload(VoucherAllocation.booking))
        .execution_options(populate_existing=True)
    )
    res = await db.execute(stmt)
    tx = res.scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="السند غير موجود")

    entity_name = None
    entity_phone = None
    if tx.entity_type == EntityType.CUSTOMER:
        c = await db.get(Customer, tx.entity_id)
        if c:
            entity_name = c.name
            entity_phone = c.phone_number
    elif tx.entity_type == EntityType.SUPPLIER:
        s = await db.get(Supplier, tx.entity_id)
        if s:
            entity_name = s.name
            entity_phone = getattr(s, "phone_number", None)

    settings_res = await db.execute(select(Settings).limit(1))
    office_settings = settings_res.scalar_one_or_none()

    allocations_data = [
        {
            "booking_id": alloc.booking_id,
            "ticket_number": alloc.booking.ticket_number if getattr(alloc, "booking", None) else f"#{alloc.booking_id}",
            "allocated_amount": float(alloc.allocated_amount),
            "target_currency": alloc.target_currency.value if hasattr(alloc.target_currency, "value") else alloc.target_currency,
            "exchange_rate": float(alloc.exchange_rate),
            "allocated_in_booking_currency": float(alloc.allocated_in_booking_currency),
        }
        for alloc in getattr(tx, "allocations", [])
    ]

    from app.services.print_service import generate_financial_voucher_html
    html = generate_financial_voucher_html(
        voucher=tx,
        entity_name=entity_name or "---",
        entity_phone=entity_phone,
        office_settings=office_settings,
        allocations=allocations_data,
        issued_by_name=current_user.full_name,
        mode=mode,
        for_browser=True,
    )
    return HTMLResponse(content=html)


# ─────────────────────────────────────────────────────────────────────────────
# 6. EXISTING ENDPOINTS (unchanged)
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/transactions/summary")
async def get_transactions_summary(
    tx_type: Optional[TransactionType] = None,
    currency: Optional[AccountCurrency] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    """إرجاع مجاميع الحركات المالية النشطة (غير الملغاة) لكل نوع وعملة عبر كامل قاعدة البيانات."""
    stmt = (
        select(
            FinancialTransaction.type,
            FinancialTransaction.currency,
            func.coalesce(func.sum(FinancialTransaction.amount), 0),
        )
        .where(FinancialTransaction.is_void.is_(False))
        .group_by(FinancialTransaction.type, FinancialTransaction.currency)
    )
    if tx_type:
        stmt = stmt.where(FinancialTransaction.type == tx_type)
    if currency:
        stmt = stmt.where(FinancialTransaction.currency == currency)
    if start_date:
        stmt = stmt.where(FinancialTransaction.transaction_date >= start_date)
    if end_date:
        stmt = stmt.where(FinancialTransaction.transaction_date <= end_date)

    res = await db.execute(stmt)
    summary = {
        "payment_in": {"YER": 0.0, "SAR": 0.0, "USD": 0.0},
        "payment_out": {"YER": 0.0, "SAR": 0.0, "USD": 0.0},
        "expense": {"YER": 0.0, "SAR": 0.0, "USD": 0.0},
    }
    for row_type, row_curr, row_sum in res.all():
        t_key = row_type.value if hasattr(row_type, "value") else str(row_type)
        c_key = row_curr.value if hasattr(row_curr, "value") else str(row_curr)
        if t_key in summary and c_key in summary[t_key]:
            summary[t_key][c_key] = float(Decimal(str(row_sum)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return summary


@router.get("/transactions")
async def list_transactions(
    tx_type: Optional[TransactionType] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(FinancialTransaction).order_by(
        desc(FinancialTransaction.transaction_date), desc(FinancialTransaction.id)
    )
    if tx_type:
        stmt = stmt.where(FinancialTransaction.type == tx_type)
    if start_date:
        stmt = stmt.where(FinancialTransaction.transaction_date >= start_date)
    if end_date:
        stmt = stmt.where(FinancialTransaction.transaction_date <= end_date)
    stmt = stmt.offset(offset).limit(limit)
    res = await db.execute(stmt)
    items = res.scalars().all()
    output = []
    for item in items:
        resp = FinancialTransactionResponse.model_validate(item)
        if item.entity_type == EntityType.CUSTOMER and item.entity_id:
            c = await db.get(Customer, item.entity_id)
            if c:
                resp.entity_name = c.name
        elif item.entity_type == EntityType.SUPPLIER and item.entity_id:
            s = await db.get(Supplier, item.entity_id)
            if s:
                resp.entity_name = s.name
        output.append(resp)
    return output


@router.get("/ledger/customer/{customer_id}")
async def get_customer_ledger(
    customer_id: int,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    from app.services.ledger_service import get_ledger_statement
    return await get_ledger_statement(db, "customer", customer_id)


@router.get("/ledger/supplier/{supplier_id}")
async def get_supplier_ledger(
    supplier_id: int,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db),
):
    from app.services.ledger_service import get_ledger_statement
    return await get_ledger_statement(db, "supplier", supplier_id)

# ─────────────────────────────────────────────────────────────────────────────
# 11. MULTI-CURRENCY LEDGER V3 (NEW)
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/ledger/v3/{entity_type}/{entity_id}")
async def get_ledger_v3(
    entity_type: str,
    entity_id: int,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    currency: Optional[str] = None,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db)
):
    from app.services.ledger_service import get_ledger_statement
    return await get_ledger_statement(db, entity_type, entity_id, from_date, to_date, currency)

@router.get("/ledger/v3/{entity_type}/{entity_id}/export")
async def export_ledger_v3(
    entity_type: str,
    entity_id: int,
    format: str,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    currency: Optional[str] = None,
    current_user: User = Depends(require_accountant_or_admin),
    db: AsyncSession = Depends(get_db)
):
    from app.services.ledger_service import get_ledger_statement
    from app.services.export_service import export_ledger_to_excel, export_ledger_to_pdf
    from fastapi.responses import Response
    
    data = await get_ledger_statement(db, entity_type, entity_id, from_date, to_date, currency)
    
    if format.lower() == "excel":
        file_bytes = export_ledger_to_excel(data)
        return Response(
            content=file_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="ledger-{entity_type}-{entity_id}.xlsx"'}
        )
    elif format.lower() == "pdf":
        file_bytes, is_pdf = export_ledger_to_pdf(data)
        if is_pdf:
            return Response(
                content=file_bytes,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="ledger-{entity_type}-{entity_id}.pdf"'}
            )
        else:
            return Response(
                content=file_bytes,
                media_type="text/html; charset=utf-8"
            )
    else:
        raise HTTPException(status_code=400, detail="صيغة التصدير غير مدعومة")
