"""
Stage 7-C2.5 Verification Suite (SQLite in-memory + real HTTP ASGI):
1. EMPLOYEE on PATCH /api/bookings/{id}/costing -> 403.
2. EMPLOYEE on GET /api/bookings/search?pending_costing=true -> 403.
3. EMPLOYEE creates booking with cost_price=0 -> visible in pending_costing=true for accountant & admin.
4. First-time costing with new supplier_name -> 200, disappears from filter, balanced BOOKING_COSTING JE (5101 Dr / Supplier Cr), updates supplier.balance & last_modified_by without changing created_by_id.
5. Same supplier: increase then decrease -> COST_ADJUSTMENT JE for diff only, supplier balance accurate.
6. Different supplier with new cost -> balanced compound JE (old supplier Dr, new supplier Cr, 5101 diff), old supplier balance returns to 0.
7. Booking created by employee with supplier and cost=0, then accountant enters cost with same supplier -> full-amount BOOKING_COSTING JE.
8. Omitting supplier_id/supplier_name while changing cost_price -> retains existing supplier.
9. Negative validation cases -> 400: short reason (<5), negative cost, no-op update, cancelled booking, cost > 0 without supplier.
10. Cancelling booking after costing was entered later -> reverses full cost from 5101 & supplier balance.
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
from app.models.booking import Booking
from app.models.customer import Customer
from app.models.settings import Settings
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.accounting_service import get_entity_balance
from app.services.counter_service import init_reference_counters
from main import app


async def _login_client(transport: ASGITransport, username: str, password: str) -> tuple[AsyncClient, dict]:
    client = AsyncClient(transport=transport, base_url="http://test")
    resp = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, f"Login failed for {username}: {resp.text}"
    headers = {"X-CSRF-Token": resp.json()["csrf_token"]}
    return client, headers


async def _run_7c2_5_tests():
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
            username="adm_c25",
            full_name="مدير 7C25",
            password_hash=get_password_hash("AdminPass123!"),
            role=UserRole.ADMIN,
            is_active=True,
        )
        emp = User(
            username="emp_c25",
            full_name="موظف 7C25",
            password_hash=get_password_hash("EmpPass123!"),
            role=UserRole.EMPLOYEE,
            is_active=True,
        )
        acc = User(
            username="acc_c25",
            full_name="محاسب 7C25",
            password_hash=get_password_hash("AccPass123!"),
            role=UserRole.ACCOUNTANT,
            is_active=True,
        )
        db.add_all([admin, emp, acc])
        db.add(Settings(id=1, office_name="مكتب 7C2.5"))
        await init_reference_counters(db)
        db.add_all([
            Account(code="1101-YER", name="الصندوق YER", account_type="ASSET", currency="YER"),
            Account(code="4101-YER", name="إيرادات المبيعات YER", account_type="REVENUE", currency="YER"),
            Account(code="4201-YER", name="رسوم الإلغاء YER", account_type="REVENUE", currency="YER"),
            Account(code="5101-YER", name="تكلفة المبيعات YER", account_type="EXPENSE", currency="YER"),
        ])
        cust = Customer(name="عميل 7C25", phone_number="770002211", balance=Decimal("0"))
        supp_existing = Supplier(name="مورد حالي 7C25", phone_number="770009911", service_type="طيران", balance=Decimal("0"))
        db.add_all([cust, supp_existing])
        await db.commit()
        await db.refresh(emp)
        await db.refresh(acc)
        await db.refresh(cust)
        await db.refresh(supp_existing)
        emp_id, acc_id, cust_id, supp_existing_id = emp.id, acc.id, cust.id, supp_existing.id

    transport = ASGITransport(app=app)
    client_emp, hdr_emp = await _login_client(transport, "emp_c25", "EmpPass123!")
    client_acc, hdr_acc = await _login_client(transport, "acc_c25", "AccPass123!")
    client_adm, hdr_adm = await _login_client(transport, "adm_c25", "AdminPass123!")

    try:
        today = date.today()
        # 3. Employee creates booking #1 with cost_price=0 and no supplier
        b1_res = await client_emp.post(
            "/api/bookings/",
            json={
                "type": "flight",
                "customer_id": cust_id,
                "cost_price": 0,
                "selling_price": 1200,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "flight_details": {
                    "passenger_name": "مسافر أول",
                    "passenger_phone": "770002211",
                    "passport_number": "P8811223",
                    "birth_date": "1991-01-10",
                    "birth_place": "صنعاء",
                    "airline_company": "اليمنية",
                    "flight_number": "IY101",
                    "departure_airport": "SAH",
                    "arrival_airport": "CAI",
                    "departure_date": (today + timedelta(days=5)).isoformat(),
                    "departure_time": "10:00",
                    "ticket_type": "oneway",
                    "passenger_category": "adult",
                },
            },
            headers=hdr_emp,
        )
        assert b1_res.status_code == 201, b1_res.text
        b1_id = b1_res.json()["id"]
        b1_ticket = b1_res.json()["ticket_number"]

        # 1. EMPLOYEE on /costing -> 403
        emp_cost = await client_emp.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 800, "supplier_id": supp_existing_id, "reason": "محاولة موظف غير مصرح بها"},
            headers=hdr_emp,
        )
        assert emp_cost.status_code == 403

        # 2. EMPLOYEE on search?pending_costing=true -> 403
        emp_filter = await client_emp.get("/api/bookings/search?pending_costing=true")
        assert emp_filter.status_code == 403

        # 3b. Accountant & Admin see b1 in pending_costing=true
        acc_filter = await client_acc.get("/api/bookings/search?pending_costing=true")
        assert acc_filter.status_code == 200
        assert any(i["id"] == b1_id for i in acc_filter.json()["items"])
        adm_filter = await client_adm.get("/api/bookings/search?pending_costing=true")
        assert adm_filter.status_code == 200
        assert any(i["id"] == b1_id for i in adm_filter.json()["items"])

        # 9. Negative validation cases before valid costing
        bad_reason = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 800, "supplier_id": supp_existing_id, "reason": "قصير"},
            headers=hdr_acc,
        )
        assert bad_reason.status_code == 400

        bad_neg = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": -10, "supplier_id": supp_existing_id, "reason": "سعر سالب للاختبار"},
            headers=hdr_acc,
        )
        assert bad_neg.status_code == 400

        bad_no_supp = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 800, "reason": "تكلفة أكبر من صفر بدون مورد"},
            headers=hdr_acc,
        )
        assert bad_no_supp.status_code == 400

        bad_noop = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 0, "reason": "لا يوجد تغيير فعلي هنا"},
            headers=hdr_acc,
        )
        assert bad_noop.status_code == 400

        # 4. First-time costing with new supplier_name -> 200
        c1_res = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={
                "cost_price": 900,
                "supplier_name": "مورد جديد 7C25",
                "reason": "اعتماد فاتورة المورد الأولية",
            },
            headers=hdr_acc,
        )
        assert c1_res.status_code == 200, c1_res.text
        c1_data = c1_res.json()
        assert float(c1_data["cost_price"]) == 900.0
        assert c1_data["created_by_id"] == emp_id
        assert c1_data["last_modified_by_name"] == "محاسب 7C25"
        new_supp_id = c1_data["supplier_id"]
        assert new_supp_id is not None

        # Disappears from pending_costing=true
        acc_filter2 = await client_acc.get("/api/bookings/search?pending_costing=true")
        assert not any(i["id"] == b1_id for i in acc_filter2.json()["items"])

        async with Session() as db:
            je1 = (
                await db.execute(
                    select(JournalEntry).where(
                        JournalEntry.reference_type == "BOOKING_COSTING",
                        JournalEntry.reference_id == b1_ticket,
                    )
                )
            ).scalar_one()
            lines1 = (
                await db.execute(select(JournalEntryLine).where(JournalEntryLine.journal_entry_id == je1.id))
            ).scalars().all()
            assert sum(l.debit_base for l in lines1) == Decimal("900.0000")
            assert sum(l.credit_base for l in lines1) == Decimal("900.0000")
            s_new = await db.get(Supplier, new_supp_id)
            assert s_new.balance == Decimal("900.0000")

        # 5. Same supplier: increase (+150 -> 1050) then decrease (-250 -> 800)
        c2_res = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 1050, "supplier_id": new_supp_id, "reason": "زيادة سعر التكلفة للمورد"},
            headers=hdr_acc,
        )
        assert c2_res.status_code == 200, c2_res.text

        c3_res = await client_adm.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 800, "supplier_id": new_supp_id, "reason": "خصم متفق عليه مع المورد"},
            headers=hdr_adm,
        )
        assert c3_res.status_code == 200, c3_res.text

        async with Session() as db:
            adj_jes = (
                await db.execute(
                    select(JournalEntry).where(
                        JournalEntry.reference_type == "COST_ADJUSTMENT",
                        JournalEntry.reference_id == b1_ticket,
                    )
                )
            ).scalars().all()
            assert len(adj_jes) == 2
            s_new = await db.get(Supplier, new_supp_id)
            assert s_new.balance == Decimal("800.0000")

        # 8. Omitting supplier_id/supplier_name while changing cost_price -> keeps existing supplier (new_supp_id)
        c4_res = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 850, "reason": "تعديل التكلفة مع إبقاء المورد"},
            headers=hdr_acc,
        )
        assert c4_res.status_code == 200, c4_res.text
        assert c4_res.json()["supplier_id"] == new_supp_id

        # 6. Different supplier with new cost (850 -> 700 on supp_existing_id)
        c5_res = await client_acc.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 700, "supplier_id": supp_existing_id, "reason": "تحويل الحجز لمورد آخر بسعر أقل"},
            headers=hdr_acc,
        )
        assert c5_res.status_code == 200, c5_res.text
        assert c5_res.json()["supplier_id"] == supp_existing_id

        async with Session() as db:
            s_old = await db.get(Supplier, new_supp_id)
            s_cur = await db.get(Supplier, supp_existing_id)
            assert s_old.balance == Decimal("0.0000")
            assert s_cur.balance == Decimal("700.0000")
            cogs_acc = (await db.execute(select(Account).where(Account.code == "5101-YER"))).scalar_one()
            cogs_bal = (
                await db.execute(
                    select(func.coalesce(func.sum(JournalEntryLine.debit_base - JournalEntryLine.credit_base), 0))
                    .where(JournalEntryLine.account_id == cogs_acc.id)
                )
            ).scalar_one()
            assert Decimal(str(cogs_bal)) == Decimal("700.0000")

        # 7. Employee creates booking #2 WITH supplier_id and cost=0, accountant enters cost with same supplier
        b2_res = await client_emp.post(
            "/api/bookings/",
            json={
                "type": "transport",
                "customer_id": cust_id,
                "supplier_id": supp_existing_id,
                "cost_price": 0,
                "selling_price": 500,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "transport_details": {
                    "passenger_name": "مسافر نقل ثان",
                    "passenger_phone": "770002211",
                    "id_number": "ID7722334",
                    "birth_date": "1993-04-12",
                    "birth_place": "عدن",
                    "transport_company": "البركة",
                    "departure_station": "صنعاء",
                    "arrival_station": "عدن",
                    "travel_date": (today + timedelta(days=3)).isoformat(),
                    "travel_time": "07:00",
                },
            },
            headers=hdr_emp,
        )
        assert b2_res.status_code == 201, b2_res.text
        b2_id = b2_res.json()["id"]
        b2_ticket = b2_res.json()["ticket_number"]

        c_b2 = await client_acc.patch(
            f"/api/bookings/{b2_id}/costing",
            json={"cost_price": 350, "supplier_id": supp_existing_id, "reason": "إدخال تكلفة النقل لنفس المورد"},
            headers=hdr_acc,
        )
        assert c_b2.status_code == 200, c_b2.text
        async with Session() as db:
            je_b2 = (
                await db.execute(
                    select(JournalEntry).where(
                        JournalEntry.reference_type == "BOOKING_COSTING",
                        JournalEntry.reference_id == b2_ticket,
                    )
                )
            ).scalar_one()
            lines_b2 = (
                await db.execute(select(JournalEntryLine).where(JournalEntryLine.journal_entry_id == je_b2.id))
            ).scalars().all()
            assert sum(l.debit_base for l in lines_b2) == Decimal("350.0000")
            s_cur = await db.get(Supplier, supp_existing_id)
            assert s_cur.balance == Decimal("1050.0000")  # 700 + 350

        # 10. Cancel b1 after costing was entered -> reverses full 700 from 5101 and supp_existing_id
        cancel_b1 = await client_adm.post(
            f"/api/bookings/{b1_id}/cancel",
            json={"cancellation_reason": "إلغاء بعد إدخال التكلفة", "refund_amount": 0, "cancellation_fee": 0},
            headers=hdr_adm,
        )
        assert cancel_b1.status_code == 200, cancel_b1.text

        async with Session() as db:
            s_cur = await db.get(Supplier, supp_existing_id)
            assert s_cur.balance == Decimal("350.0000")  # only b2 remains
            cogs_acc = (await db.execute(select(Account).where(Account.code == "5101-YER"))).scalar_one()
            cogs_bal = (
                await db.execute(
                    select(func.coalesce(func.sum(JournalEntryLine.debit_base - JournalEntryLine.credit_base), 0))
                    .where(JournalEntryLine.account_id == cogs_acc.id)
                )
            ).scalar_one()
            assert Decimal(str(cogs_bal)) == Decimal("350.0000")

        # 9b. Cancelled booking costing -> 400
        bad_cancelled = await client_adm.patch(
            f"/api/bookings/{b1_id}/costing",
            json={"cost_price": 500, "supplier_id": supp_existing_id, "reason": "محاولة تعديل حجز ملغي"},
            headers=hdr_adm,
        )
        assert bad_cancelled.status_code == 400
    finally:
        await client_emp.aclose()
        await client_acc.aclose()
        await client_adm.aclose()
        app.dependency_overrides.clear()
        await engine.dispose()


def test_stage_7c2_5_costing_and_pending_filter():
    asyncio.run(_run_7c2_5_tests())
