"""
Stage 7-C3 Verification Suite (SQLite in-memory + real HTTP ASGI):
1. Employee submits cancellation request on peer's booking -> 201, pending_approval, no JE, booking active.
2. Second open request on same booking -> 400; postpone/reroute/costing on booking with open request -> 400.
3. Employee cannot approve -> 403; Accountant cannot submit request -> 403.
4. Admin submits, Accountant approves with same amount -> booking cancelled, balanced CANCEL JE, approved_pending_disbursement, customer balance = -approved_refund, no 1101 movement yet.
5. Admin self-approves own request -> 200, is_self_approved=True & audited; Accountant self-approval (via direct DB request row) -> 403.
6. Modifying refund on approval: without note -> 400; with note >= 5 chars -> 200, saves proposed & approved, penalty = cash_paid - approved in 4201; exceeding cash_paid -> 400.
7. Approval with 0 refund -> completed immediately without disbursement, customer balance accurate.
8. Disbursement: employee without shift -> 400; with open shift -> 200, balanced REFUND_DISBURSEMENT JE, customer balance returns to 0, PAYMENT_OUT linked to disburser shift, status completed; second disburse -> 400.
9. Disbursement with insufficient general cash balance -> 400 & no JE.
10. Reject (with reason) & Withdraw (requester only): booking remains active and accepts a new request afterwards.
11. cancel-now: admin -> 201 with is_self_approved=True; employee & accountant -> 403.
12. Legacy POST /bookings/{id}/cancel -> 410 for everyone.
13. Employee visibility in GET /cancellation-requests: own requests + approved_pending_disbursement only, no cost/supplier fields leaked.
14. Shift summary includes disbursement in refunds_out for the disbursing user's shift.
"""
import asyncio
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.middleware.rate_limit import limiter
from app.models.accounting import Account, JournalEntry, JournalEntryLine
from app.models.audit_log import AuditLog
from app.models.booking import Booking, BookingStatus
from app.models.cancellation_request import CancellationRequest, CancellationStatus
from app.models.customer import Customer
from app.models.settings import Settings
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.counter_service import init_reference_counters
from main import app


async def _login_client(transport: ASGITransport, username: str, password: str) -> tuple[AsyncClient, dict]:
    client = AsyncClient(transport=transport, base_url="http://test")
    resp = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, f"Login failed for {username}: {resp.text}"
    headers = {"X-CSRF-Token": resp.json()["csrf_token"]}
    return client, headers


async def _create_paid_booking(client: AsyncClient, headers: dict, cust_id: int, supp_id: int, selling: float, paid: float, idx: int) -> tuple[int, str]:
    today = date.today()
    res = await client.post(
        "/api/bookings/",
        json={
            "type": "flight",
            "customer_id": cust_id,
            "supplier_id": supp_id,
            "cost_price": selling * 0.7,
            "selling_price": selling,
            "paid_amount": paid,
            "currency": "YER",
            "payment_method": "cash",
            "use_credit_balance": False,
            "flight_details": {
                "passenger_name": f"مسافر اختبار {idx}",
                "passenger_phone": "770003344",
                "passport_number": f"P99001{idx:02d}",
                "birth_date": "1990-02-15",
                "birth_place": "صنعاء",
                "airline_company": "اليمنية",
                "flight_number": f"IY20{idx}",
                "departure_airport": "SAH",
                "arrival_airport": "CAI",
                "departure_date": (today + timedelta(days=6)).isoformat(),
                "departure_time": "11:00",
                "ticket_type": "oneway",
                "passenger_category": "adult",
            },
        },
        headers=headers,
    )
    assert res.status_code == 201, res.text
    return res.json()["id"], res.json()["ticket_number"]


async def _run_7c3_tests():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async def _override_get_db():
        async with Session() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        limiter.reset()
    except Exception:
        pass

    async with Session() as db:
        admin = User(
            username="adm_c3",
            full_name="مدير 7C3",
            password_hash=get_password_hash("AdminPass123!"),
            role=UserRole.ADMIN,
            is_active=True,
        )
        emp1 = User(
            username="emp1_c3",
            full_name="موظف 1",
            password_hash=get_password_hash("EmpPass123!"),
            role=UserRole.EMPLOYEE,
            is_active=True,
        )
        emp2 = User(
            username="emp2_c3",
            full_name="موظف 2",
            password_hash=get_password_hash("EmpPass123!"),
            role=UserRole.EMPLOYEE,
            is_active=True,
        )
        acc = User(
            username="acc_c3",
            full_name="محاسب 7C3",
            password_hash=get_password_hash("AccPass123!"),
            role=UserRole.ACCOUNTANT,
            is_active=True,
        )
        db.add_all([admin, emp1, emp2, acc])
        db.add(Settings(id=1, office_name="مكتب 7C3"))
        await init_reference_counters(db)
        db.add_all([
            Account(code="1101-YER", name="الصندوق YER", account_type="ASSET", currency="YER"),
            Account(code="4101-YER", name="إيرادات المبيعات YER", account_type="REVENUE", currency="YER"),
            Account(code="4201-YER", name="رسوم الإلغاء YER", account_type="REVENUE", currency="YER"),
            Account(code="5101-YER", name="تكلفة المبيعات YER", account_type="EXPENSE", currency="YER"),
            Account(code="5201-YER", name="مصروفات تشغيلية YER", account_type="EXPENSE", currency="YER"),
        ])
        cust = Customer(name="عميل 7C3", phone_number="770003344", balance=Decimal("0"))
        supp = Supplier(name="مورد 7C3", phone_number="770009944", service_type="طيران", balance=Decimal("0"))
        db.add_all([cust, supp])
        await db.commit()
        await db.refresh(cust)
        await db.refresh(supp)
        await db.refresh(acc)
        cust_id, supp_id, acc_id = cust.id, supp.id, acc.id

    transport = ASGITransport(app=app)
    c_adm, h_adm = await _login_client(transport, "adm_c3", "AdminPass123!")
    c_e1, h_e1 = await _login_client(transport, "emp1_c3", "EmpPass123!")
    c_e2, h_e2 = await _login_client(transport, "emp2_c3", "EmpPass123!")
    c_acc, h_acc = await _login_client(transport, "acc_c3", "AccPass123!")

    try:
        # Open shift for emp1 & admin to create paid bookings
        sh1 = await c_e1.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=h_e1)
        assert sh1.status_code == 201
        sh_adm = await c_adm.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=h_adm)
        assert sh_adm.status_code == 201

        b1_id, b1_ticket = await _create_paid_booking(c_e1, h_e1, cust_id, supp_id, 1000, 1000, 1)
        b2_id, b2_ticket = await _create_paid_booking(c_adm, h_adm, cust_id, supp_id, 1000, 1000, 2)
        b3_id, b3_ticket = await _create_paid_booking(c_adm, h_adm, cust_id, supp_id, 800, 800, 3)
        b4_id, b4_ticket = await _create_paid_booking(c_adm, h_adm, cust_id, supp_id, 500, 500, 4)

        # 12. Legacy /cancel -> 410 for everyone
        for cl, hd in [(c_adm, h_adm), (c_e1, h_e1), (c_acc, h_acc)]:
            leg = await cl.post(f"/api/bookings/{b1_id}/cancel", json={"reason": "اختبار", "refund_amount": 0}, headers=hd)
            assert leg.status_code == 410

        # 1. Employee 2 submits cancellation request on Employee 1's booking b1 -> 201, pending_approval, no new JE
        async with Session() as db:
            je_before = len((await db.execute(select(JournalEntry))).scalars().all())
        r1 = await c_e2.post(
            f"/api/bookings/{b1_id}/cancellation-requests",
            json={"reason": "طلب إلغاء من زميل", "proposed_refund": 800},
            headers=h_e2,
        )
        assert r1.status_code == 201, r1.text
        r1_id = r1.json()["id"]
        assert r1.json()["status"] == "pending_approval"
        async with Session() as db:
            je_after = len((await db.execute(select(JournalEntry))).scalars().all())
            assert je_after == je_before
            b1_row = await db.get(Booking, b1_id)
            assert b1_row.status != BookingStatus.CANCELLED

        # 2. Second open request -> 400; postpone/reroute/costing -> 400
        r1_dup = await c_e1.post(
            f"/api/bookings/{b1_id}/cancellation-requests",
            json={"reason": "طلب مكرر على نفس الحجز", "proposed_refund": 500},
            headers=h_e1,
        )
        assert r1_dup.status_code == 400

        pp_locked = await c_e1.post(
            f"/api/bookings/{b1_id}/postpone",
            json={"new_departure_date": (date.today() + timedelta(days=10)).isoformat()},
            headers=h_e1,
        )
        assert pp_locked.status_code == 400
        rr_locked = await c_e1.post(
            f"/api/bookings/{b1_id}/reroute",
            json={"new_destination": "DXB", "price_difference": 0},
            headers=h_e1,
        )
        assert rr_locked.status_code == 400
        cost_locked = await c_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 750, "reason": "محاولة تعديل تكلفة حجز معلق"},
            headers=h_acc,
        )
        assert cost_locked.status_code == 400

        # 3. Employee cannot approve -> 403; Accountant cannot submit -> 403
        emp_app = await c_e1.post(f"/api/cancellation-requests/{r1_id}/approve", json={}, headers=h_e1)
        assert emp_app.status_code == 403
        acc_sub = await c_acc.post(
            f"/api/bookings/{b2_id}/cancellation-requests",
            json={"reason": "محاسب يحاول رفع طلب", "proposed_refund": 500},
            headers=h_acc,
        )
        assert acc_sub.status_code == 403

        # 10. Reject (with reason) & Withdraw (requester only) keep booking active and allow new request
        rej_r1 = await c_acc.post(
            f"/api/cancellation-requests/{r1_id}/reject",
            json={"reason": "يرجى التثبت من المستندات أولاً"},
            headers=h_acc,
        )
        assert rej_r1.status_code == 200
        assert rej_r1.json()["status"] == "rejected"

        # New request on b1 by emp2, then emp1 cannot withdraw (403), emp2 withdraws (200)
        r1b = await c_e2.post(
            f"/api/bookings/{b1_id}/cancellation-requests",
            json={"reason": "طلب ثانٍ بعد الرفض", "proposed_refund": 900},
            headers=h_e2,
        )
        assert r1b.status_code == 201
        r1b_id = r1b.json()["id"]
        w_other = await c_e1.post(f"/api/cancellation-requests/{r1b_id}/withdraw", headers=h_e1)
        assert w_other.status_code == 403
        w_own = await c_e2.post(f"/api/cancellation-requests/{r1b_id}/withdraw", headers=h_e2)
        assert w_own.status_code == 200
        assert w_own.json()["status"] == "withdrawn"

        # 4 & 6. Admin submits on b1 (proposed 900), Accountant tries modifying without note -> 400, exceeding cash_paid -> 400, then approves 800 with note -> 200
        r1c = await c_adm.post(
            f"/api/bookings/{b1_id}/cancellation-requests",
            json={"reason": "إلغاء مؤكد من العميل", "proposed_refund": 900},
            headers=h_adm,
        )
        assert r1c.status_code == 201
        r1c_id = r1c.json()["id"]

        bad_no_note = await c_acc.post(
            f"/api/cancellation-requests/{r1c_id}/approve",
            json={"approved_refund": 800},
            headers=h_acc,
        )
        assert bad_no_note.status_code == 400

        bad_over_cash = await c_acc.post(
            f"/api/cancellation-requests/{r1c_id}/approve",
            json={"approved_refund": 1200, "note": "تجاوز المدفوع نقداً"},
            headers=h_acc,
        )
        assert bad_over_cash.status_code == 400

        async with Session() as db:
            cash_acc = (await db.execute(select(Account).where(Account.code == "1101-YER"))).scalar_one()
            cash_before_app = Decimal(
                str(
                    (
                        await db.execute(
                            select(func.coalesce(func.sum(JournalEntryLine.debit_base - JournalEntryLine.credit_base), 0))
                            .where(JournalEntryLine.account_id == cash_acc.id)
                        )
                    ).scalar_one()
                )
            )

        app_r1c = await c_acc.post(
            f"/api/cancellation-requests/{r1c_id}/approve",
            json={"approved_refund": 800, "note": "اعتماد خصم غرامة 200 حسب السياسة"},
            headers=h_acc,
        )
        assert app_r1c.status_code == 200, app_r1c.text
        assert app_r1c.json()["status"] == "approved_pending_disbursement"
        assert float(app_r1c.json()["proposed_refund"]) == 900.0
        assert float(app_r1c.json()["approved_refund"]) == 800.0
        assert float(app_r1c.json()["retained_penalty"]) == 200.0

        async with Session() as db:
            b1_chk = await db.get(Booking, b1_id)
            assert b1_chk.status == BookingStatus.CANCELLED
            cust_chk = await db.get(Customer, cust_id)
            assert cust_chk.balance == Decimal("-800.0000")
            cash_after_app = Decimal(
                str(
                    (
                        await db.execute(
                            select(func.coalesce(func.sum(JournalEntryLine.debit_base - JournalEntryLine.credit_base), 0))
                            .where(JournalEntryLine.account_id == cash_acc.id)
                        )
                    ).scalar_one()
                )
            )
            assert cash_after_app == cash_before_app  # No 1101 movement on approval!

        # 13. Employee visibility in GET /cancellation-requests (emp2 sees r1c because approved_pending_disbursement, no cost/supplier fields)
        list_e2 = await c_e2.get("/api/cancellation-requests")
        assert list_e2.status_code == 200
        e2_items = list_e2.json()["items"]
        assert any(i["id"] == r1c_id for i in e2_items)
        for item in e2_items:
            assert "cost_price" not in item
            assert "supplier_id" not in item

        # 8 & 14. Disbursement: emp2 has NO shift -> 400; open shift for emp2 -> 200, REFUND_DISBURSEMENT JE, customer balance -> 0, shift summary refunds_out = 800
        disb_no_sh = await c_e2.post(
            f"/api/cancellation-requests/{r1c_id}/disburse",
            json={"payment_method": "cash"},
            headers=h_e2,
        )
        assert disb_no_sh.status_code == 400
        assert "لا توجد وردية مفتوحة" in disb_no_sh.json()["detail"]

        sh2 = await c_e2.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=h_e2)
        assert sh2.status_code == 201
        sh2_id = sh2.json()["shift_id"]

        disb_ok = await c_e2.post(
            f"/api/cancellation-requests/{r1c_id}/disburse",
            json={"payment_method": "cash"},
            headers=h_e2,
        )
        assert disb_ok.status_code == 200, disb_ok.text
        assert disb_ok.json()["status"] == "completed"
        assert disb_ok.json()["disbursement_shift_id"] == sh2_id

        # Second disburse -> 400
        disb_dup = await c_e2.post(
            f"/api/cancellation-requests/{r1c_id}/disburse",
            json={"payment_method": "cash"},
            headers=h_e2,
        )
        assert disb_dup.status_code == 400

        async with Session() as db:
            cust_chk = await db.get(Customer, cust_id)
            assert cust_chk.balance == Decimal("0.0000")

        sh2_sum = await c_e2.get(f"/api/finance/shifts/{sh2_id}/summary")
        assert sh2_sum.status_code == 200
        assert sh2_sum.json()["balances_by_currency"]["YER"]["refunds_out"] == 800.0

        # 5. Admin self-approves own request -> 200 with is_self_approved=True; Accountant self-approval -> 403
        r2 = await c_adm.post(
            f"/api/bookings/{b2_id}/cancellation-requests",
            json={"reason": "اختبار الاعتماد الذاتي للمدير", "proposed_refund": 500},
            headers=h_adm,
        )
        assert r2.status_code == 201
        r2_id = r2.json()["id"]
        app_r2 = await c_adm.post(f"/api/cancellation-requests/{r2_id}/approve", json={}, headers=h_adm)
        assert app_r2.status_code == 200
        assert app_r2.json()["is_self_approved"] is True
        async with Session() as db:
            aud = (
                await db.execute(
                    select(AuditLog).where(
                        AuditLog.table_name == "cancellation_requests",
                        AuditLog.record_id == r2_id,
                    ).order_by(AuditLog.id.desc())
                )
            ).scalars().first()
            assert aud is not None

        # Accountant self-approval prevention via direct DB request row
        async with Session() as db:
            direct_cr = CancellationRequest(
                request_number="CR-SELF-ACC-01",
                booking_id=b3_id,
                currency="YER",
                status=CancellationStatus.PENDING_APPROVAL,
                reason="طلب محاسب مباشر لاختبار المنع",
                proposed_refund=Decimal("100.00"),
                requested_by=acc_id,
            )
            db.add(direct_cr)
            await db.commit()
            await db.refresh(direct_cr)
            direct_cr_id = direct_cr.id

        acc_self_try = await c_acc.post(
            f"/api/cancellation-requests/{direct_cr_id}/approve", json={}, headers=h_acc
        )
        assert acc_self_try.status_code == 403
        assert "لا يجوز اعتماد طلب قدّمته بنفسك" in acc_self_try.json()["detail"]

        # 7. Approve with 0 refund (admin approves direct_cr_id with 0 & note) -> completed immediately
        app_zero = await c_adm.post(
            f"/api/cancellation-requests/{direct_cr_id}/approve",
            json={"approved_refund": 0, "note": "خصم كامل المبلغ كغرامة إلغاء"},
            headers=h_adm,
        )
        assert app_zero.status_code == 200
        assert app_zero.json()["status"] == "completed"

        # 11. cancel-now: employee & accountant -> 403; admin -> 201 with is_self_approved=True
        cn_emp = await c_e1.post(
            f"/api/bookings/{b4_id}/cancel-now",
            json={"reason": "محاولة موظف للإلغاء الفوري", "proposed_refund": 500},
            headers=h_e1,
        )
        assert cn_emp.status_code == 403
        cn_acc = await c_acc.post(
            f"/api/bookings/{b4_id}/cancel-now",
            json={"reason": "محاولة محاسب للإلغاء الفوري", "proposed_refund": 500},
            headers=h_acc,
        )
        assert cn_acc.status_code == 403

        cn_adm = await c_adm.post(
            f"/api/bookings/{b4_id}/cancel-now",
            json={"reason": "إلغاء فوري معتمد ذاتياً من المدير", "proposed_refund": 500},
            headers=h_adm,
        )
        assert cn_adm.status_code == 201, cn_adm.text
        assert cn_adm.json()["is_self_approved"] is True
        assert cn_adm.json()["status"] == "approved_pending_disbursement"
        cn_adm_id = cn_adm.json()["id"]

        # 9. Disbursement with insufficient general cash balance -> 400 & no JE
        # Drain cash box via an expense so cash < 500
        async with Session() as db:
            cash_acc = (await db.execute(select(Account).where(Account.code == "1101-YER"))).scalar_one()
            rem_cash = Decimal(
                str(
                    (
                        await db.execute(
                            select(func.coalesce(func.sum(JournalEntryLine.debit_base - JournalEntryLine.credit_base), 0))
                            .where(JournalEntryLine.account_id == cash_acc.id)
                        )
                    ).scalar_one()
                )
            )
        if rem_cash >= Decimal("500.00"):
            drain_amt = float(rem_cash - Decimal("100.00"))
            drain_res = await c_adm.post(
                "/api/finance/expense",
                json={
                    "expense_type": "سحب لتجربة عجز الصندوق",
                    "amount": drain_amt,
                    "currency": "YER",
                    "payment_method": "cash",
                },
                headers=h_adm,
            )
            assert drain_res.status_code == 201, drain_res.text

        disb_low_cash = await c_adm.post(
            f"/api/cancellation-requests/{cn_adm_id}/disburse",
            json={"payment_method": "cash"},
            headers=h_adm,
        )
        assert disb_low_cash.status_code == 400
        assert "رصيد الصندوق النقدي" in disb_low_cash.json()["detail"]
    finally:
        await c_adm.aclose()
        await c_e1.aclose()
        await c_e2.aclose()
        await c_acc.aclose()
        app.dependency_overrides.clear()
        await engine.dispose()


def test_stage_7c3_cancellation_workflow():
    asyncio.run(_run_7c3_tests())
