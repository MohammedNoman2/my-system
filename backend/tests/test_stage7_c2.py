"""
Stage 7-C2 Verification Suite (SQLite in-memory + real HTTP ASGI):
1. Cross-employee postpone (flight & transport) -> 200, keeps original employee_id, sets last_modified_by/at & audit old/new_data.
2. Postpone after 24h from creation by employee -> 200, returns exact target_date (for transport).
3. Non-financial reroute (diff == 0) by peer after 48h -> 200.
4. Financial reroute (diff != 0):
   (a) employee within 24h without reason -> 400
   (b) employee within 24h with reason < 5 chars -> 400
   (c) employee within 24h with valid reason -> 200 + REROUTE journal entry + updated selling_price/remaining_amount
   (d) employee after 24h -> 403 & no mutation
   (e) accountant after 24h with valid reason -> 200
   (f) admin -> 200
   (g) negative diff causing selling_price < 0 -> 400
5. Cancelled booking: postpone & reroute -> 400.
6. GET /api/bookings/by-ticket/{ticket_number}: exact match 200 (hides cost_price for employee), missing/partial -> 404, unauthenticated -> 401, not shadowed by /{id}.
7. last_modified_by_name & last_modified_at appear in by-ticket after edit while created_by_name stays unchanged.
8. Regression: cancel_booking still rejects cross-employee (403) and employee > 24h (403).
"""
import asyncio
import json
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.middleware.rate_limit import limiter
from app.models.accounting import Account, JournalEntry
from app.models.audit_log import AuditLog
from app.models.booking import Booking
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


async def _run_7c2_tests():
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
            username="adm_c2",
            full_name="مدير 7C2",
            password_hash=get_password_hash("AdminPass123!"),
            role=UserRole.ADMIN,
            is_active=True,
        )
        emp_a = User(
            username="emp_a_c2",
            full_name="موظف أ",
            password_hash=get_password_hash("EmpPass123!"),
            role=UserRole.EMPLOYEE,
            is_active=True,
        )
        emp_b = User(
            username="emp_b_c2",
            full_name="موظف ب",
            password_hash=get_password_hash("EmpPass123!"),
            role=UserRole.EMPLOYEE,
            is_active=True,
        )
        acc = User(
            username="acc_c2",
            full_name="محاسب 7C2",
            password_hash=get_password_hash("AccPass123!"),
            role=UserRole.ACCOUNTANT,
            is_active=True,
        )
        db.add_all([admin, emp_a, emp_b, acc])
        db.add(Settings(id=1, office_name="مكتب الاختبار"))

        await init_reference_counters(db)

        db.add_all([
            Account(code="1101-YER", name="الصندوق YER", account_type="ASSET", currency="YER"),
            Account(code="4101-YER", name="إيرادات المبيعات YER", account_type="REVENUE", currency="YER"),
            Account(code="4201-YER", name="رسوم الإلغاء YER", account_type="REVENUE", currency="YER"),
            Account(code="5101-YER", name="تكلفة المبيعات YER", account_type="EXPENSE", currency="YER"),
        ])

        cust = Customer(name="عميل اختبار 7C2", phone_number="770001122", balance=Decimal("0"))
        supp = Supplier(name="مورد اختبار 7C2", phone_number="770009988", service_type="طيران", balance=Decimal("0"))
        db.add_all([cust, supp])
        await db.commit()
        await db.refresh(cust)
        await db.refresh(supp)
        await db.refresh(emp_a)
        await db.refresh(emp_b)
        cust_id, supp_id = cust.id, supp.id
        emp_a_id, emp_b_id = emp_a.id, emp_b.id

    transport = ASGITransport(app=app)
    client_a, hdr_a = await _login_client(transport, "emp_a_c2", "EmpPass123!")
    client_b, hdr_b = await _login_client(transport, "emp_b_c2", "EmpPass123!")
    client_acc, hdr_acc = await _login_client(transport, "acc_c2", "AccPass123!")
    client_adm, hdr_adm = await _login_client(transport, "adm_c2", "AdminPass123!")
    anon_client = AsyncClient(transport=transport, base_url="http://test")

    try:
        today = date.today()
        # Employee A creates a flight booking and a transport booking
        fl_res = await client_a.post(
            "/api/bookings/",
            json={
                "type": "flight",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "cost_price": 800,
                "selling_price": 1000,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "flight_details": {
                    "passenger_name": "مسافر طيران أ",
                    "passenger_phone": "770001122",
                    "passport_number": "P9081726",
                    "birth_date": "1990-05-15",
                    "birth_place": "صنعاء",
                    "airline_company": "اليمنية",
                    "flight_number": "IY771",
                    "departure_airport": "SAH",
                    "arrival_airport": "CAI",
                    "departure_date": (today + timedelta(days=5)).isoformat(),
                    "departure_time": "10:00",
                    "ticket_type": "oneway",
                    "passenger_category": "adult",
                },
            },
            headers=hdr_a,
        )
        assert fl_res.status_code == 201, fl_res.text
        fl_id = fl_res.json()["id"]
        fl_ticket = fl_res.json()["ticket_number"]

        tr_res = await client_a.post(
            "/api/bookings/",
            json={
                "type": "transport",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "cost_price": 400,
                "selling_price": 600,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "transport_details": {
                    "passenger_name": "مسافر نقل أ",
                    "passenger_phone": "770001122",
                    "id_number": "ID8829103",
                    "birth_date": "1992-03-20",
                    "birth_place": "عدن",
                    "transport_company": "البركة",
                    "departure_station": "صنعاء",
                    "arrival_station": "الرياض",
                    "travel_date": (today + timedelta(days=4)).isoformat(),
                    "travel_time": "08:00",
                },
            },
            headers=hdr_a,
        )
        assert tr_res.status_code == 201, tr_res.text
        tr_id = tr_res.json()["id"]
        tr_ticket = tr_res.json()["ticket_number"]

        # 6. by-ticket exact lookup checks
        # Unauthenticated -> 401
        unauth_res = await anon_client.get(f"/api/bookings/by-ticket/{fl_ticket}")
        assert unauth_res.status_code == 401

        # Partial or missing -> 404
        partial_res = await client_b.get(f"/api/bookings/by-ticket/{fl_ticket[:4]}")
        assert partial_res.status_code == 404
        assert "لا يوجد حجز بهذا الرقم" in partial_res.json()["detail"]

        # Peer Employee B exact lookup (with whitespace & lowercase) -> 200 without cost_price/profit
        exact_res = await client_b.get(f"/api/bookings/by-ticket/ {fl_ticket.lower()} ")
        assert exact_res.status_code == 200, exact_res.text
        exact_data = exact_res.json()
        assert exact_data["ticket_number"] == fl_ticket
        assert "cost_price" not in exact_data
        assert "profit" not in exact_data
        assert exact_data["created_by_name"] == "موظف أ"
        assert exact_data["last_modified_by_name"] is None

        # 1. Cross-employee postpone (Flight) by Employee B on Employee A's booking
        new_fl_date = (today + timedelta(days=10)).isoformat()
        pp_fl = await client_b.post(
            f"/api/bookings/{fl_id}/postpone",
            json={
                "new_departure_date": new_fl_date,
                "new_departure_time": "14:30",
                "reason": "تأجيل بناءً على طلب العميل",
            },
            headers=hdr_b,
        )
        assert pp_fl.status_code == 200, pp_fl.text
        assert pp_fl.json()["new_date"] == new_fl_date

        # Verify creator unchanged, last_modified set, and audit log fields
        async with Session() as db:
            b_row = (await db.execute(select(Booking).where(Booking.id == fl_id))).scalar_one()
            assert b_row.employee_id == emp_a_id
            assert b_row.last_modified_by == emp_b_id
            assert b_row.last_modified_at is not None

            audit_row = (
                await db.execute(
                    select(AuditLog)
                    .where(AuditLog.table_name == "bookings", AuditLog.record_id == fl_id, AuditLog.action == "UPDATE")
                    .order_by(AuditLog.id.desc())
                )
            ).scalars().first()
            assert audit_row is not None
            old_d = json.loads(audit_row.old_data) if isinstance(audit_row.old_data, str) else audit_row.old_data
            new_d = json.loads(audit_row.new_data) if isinstance(audit_row.new_data, str) else audit_row.new_data
            assert old_d["action"] == "postpone"
            assert "old_date" in old_d
            assert new_d["new_date"] == new_fl_date
            assert new_d["original_creator_id"] == emp_a_id
            assert new_d["modified_by_id"] == emp_b_id
            assert new_d["is_cross_employee"] is True

        # 7. by-ticket shows last_modified_by_name & last_modified_at while created_by_name stays Employee A
        after_pp = await client_b.get(f"/api/bookings/by-ticket/{fl_ticket}")
        assert after_pp.status_code == 200
        assert after_pp.json()["created_by_name"] == "موظف أ"
        assert after_pp.json()["last_modified_by_name"] == "موظف ب"
        assert after_pp.json()["last_modified_at"] is not None

        # 2. Age transport booking > 24h & postpone by Employee B -> 200 & returns exact new_travel_date
        async with Session() as db:
            tr_row = (await db.execute(select(Booking).where(Booking.id == tr_id))).scalar_one()
            tr_row.created_at = datetime.now(timezone.utc) - timedelta(hours=48)
            await db.commit()

        new_tr_date = (today + timedelta(days=12)).isoformat()
        pp_tr = await client_b.post(
            f"/api/bookings/{tr_id}/postpone",
            json={"new_travel_date": new_tr_date, "reason": "تأجيل نقل بعد 48 ساعة"},
            headers=hdr_b,
        )
        assert pp_tr.status_code == 200, pp_tr.text
        assert pp_tr.json()["new_date"] == new_tr_date

        # 3. Non-financial reroute (diff == 0) by peer after 48h -> 200
        rr_nonfin = await client_b.post(
            f"/api/bookings/{tr_id}/reroute",
            json={"new_destination": "جدة", "price_difference": 0},
            headers=hdr_b,
        )
        assert rr_nonfin.status_code == 200, rr_nonfin.text

        # 4. Financial reroute rules
        # (a) Employee within 24h without reason -> 400
        rr_no_reason = await client_b.post(
            f"/api/bookings/{fl_id}/reroute",
            json={"new_destination": "RUH", "price_difference": 200},
            headers=hdr_b,
        )
        assert rr_no_reason.status_code == 400
        assert "سبب التعديل المالي إلزامي" in rr_no_reason.json()["detail"]

        # (b) Reason < 5 chars -> 400
        rr_short_reason = await client_b.post(
            f"/api/bookings/{fl_id}/reroute",
            json={"new_destination": "RUH", "price_difference": 200, "reason": "تغير"},
            headers=hdr_b,
        )
        assert rr_short_reason.status_code == 400

        # (g) Negative diff making selling_price < 0 -> 400
        rr_neg = await client_b.post(
            f"/api/bookings/{fl_id}/reroute",
            json={"new_destination": "RUH", "price_difference": -1500, "reason": "خصم يتجاوز السعر"},
            headers=hdr_b,
        )
        assert rr_neg.status_code == 400

        # (c) Valid financial reroute within 24h by employee -> 200 + REROUTE JE + updated prices
        rr_valid_emp = await client_b.post(
            f"/api/bookings/{fl_id}/reroute",
            json={"new_destination": "DXB", "price_difference": 250, "reason": "ترقية المسار إلى دبي"},
            headers=hdr_b,
        )
        assert rr_valid_emp.status_code == 200, rr_valid_emp.text
        async with Session() as db:
            b_fl = (await db.execute(select(Booking).where(Booking.id == fl_id))).scalar_one()
            assert b_fl.selling_price == Decimal("1250.0000")
            assert b_fl.remaining_amount == Decimal("1250.0000")
            je_reroute = (
                await db.execute(
                    select(JournalEntry).where(
                        JournalEntry.reference_type == "REROUTE",
                        JournalEntry.reference_id == fl_ticket,
                    )
                )
            ).scalars().all()
            assert len(je_reroute) == 1

        # (d) Employee financial reroute after 24h (on tr_id which is 48h old) -> 403 & unchanged
        rr_emp_old = await client_b.post(
            f"/api/bookings/{tr_id}/reroute",
            json={"new_destination": "مكة", "price_difference": 100, "reason": "محاولة تعديل مالي بعد 48 ساعة"},
            headers=hdr_b,
        )
        assert rr_emp_old.status_code == 403
        assert "يتطلب محاسباً أو مدير النظام" in rr_emp_old.json()["detail"]
        async with Session() as db:
            b_tr_chk = (await db.execute(select(Booking).where(Booking.id == tr_id))).scalar_one()
            assert b_tr_chk.selling_price == Decimal("600.0000")

        # (e) Accountant after 24h with valid reason -> 200
        rr_acc_old = await client_acc.post(
            f"/api/bookings/{tr_id}/reroute",
            json={"new_destination": "مكة", "price_difference": 100, "reason": "موافقة المحاسب على فارق المسار"},
            headers=hdr_acc,
        )
        assert rr_acc_old.status_code == 200, rr_acc_old.text

        # (f) Admin after 24h -> 200
        rr_adm_old = await client_adm.post(
            f"/api/bookings/{tr_id}/reroute",
            json={"new_destination": "المدينة", "price_difference": 50, "reason": "تعديل إداري إضافي على السعر"},
            headers=hdr_adm,
        )
        assert rr_adm_old.status_code == 200, rr_adm_old.text

        # 8. Stage 7-C3 update: direct /cancel returns 410, while employee can submit cancellation request for peer or >24h booking
        direct_cancel_gone = await client_b.post(
            f"/api/bookings/{fl_id}/cancel",
            json={"reason": "محاولة إلغاء مباشر", "refund_amount": 0},
            headers=hdr_b,
        )
        assert direct_cancel_gone.status_code == 410

        req_old_own = await client_a.post(
            f"/api/bookings/{tr_id}/cancellation-requests",
            json={"reason": "طلب إلغاء حجز قديم بعد 48 ساعة", "proposed_refund": 0},
            headers=hdr_a,
        )
        assert req_old_own.status_code == 201, req_old_own.text

        # 5. Cancelled booking via workflow: peer submits request, admin approves -> booking cancelled, postpone & reroute -> 400
        req_fl = await client_b.post(
            f"/api/bookings/{fl_id}/cancellation-requests",
            json={"reason": "إلغاء الحجز للاختبار", "proposed_refund": 0},
            headers=hdr_b,
        )
        assert req_fl.status_code == 201, req_fl.text
        approve_fl = await client_adm.post(
            f"/api/cancellation-requests/{req_fl.json()['id']}/approve",
            json={},
            headers=hdr_adm,
        )
        assert approve_fl.status_code == 200, approve_fl.text

        pp_cancelled = await client_b.post(
            f"/api/bookings/{fl_id}/postpone",
            json={"new_departure_date": (today + timedelta(days=20)).isoformat()},
            headers=hdr_b,
        )
        assert pp_cancelled.status_code == 400

        rr_cancelled = await client_adm.post(
            f"/api/bookings/{fl_id}/reroute",
            json={"new_destination": "AMM", "price_difference": 0},
            headers=hdr_adm,
        )
        assert rr_cancelled.status_code == 400
    finally:
        await client_a.aclose()
        await client_b.aclose()
        await client_acc.aclose()
        await client_adm.aclose()
        await anon_client.aclose()
        app.dependency_overrides.clear()
        await engine.dispose()


def test_stage_7c2_cross_employee_and_financial_reroute():
    asyncio.run(_run_7c2_tests())
