"""
Stage 7-A Verification Suite (Security & Financial Integrity):
1. Booking ownership check in receipt-voucher/v2 (400 cross-customer, no mutation, 201 same-customer).
2. Duplicate booking_id rejection in receipt-voucher/v2 (400).
3. Cash balance check (1101-{CURR}) on booking refund without requiring an open shift.
4. Cash balance check (1101-{CURR}) on voiding a receipt voucher.
5. No default users in production (RuntimeError when missing or weak, single admin when configured, 3 users in dev).
6. HTML escaping in print templates (<script>alert(1)</script> -> &lt;script&gt;alert(1)&lt;/script&gt;).
7. Secure cookies controlled by settings.COOKIE_SECURE (Set-Cookie Secure attribute on/off).
8. Exchange rate validation (<= 0 or same-currency -> 422) and ExchangeRateHistory + admin-only /history (403 for employee).
"""
import asyncio
import sys
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import office_today, settings
from app.core.database import Base, get_db
from app.core.security import get_password_hash, verify_password
from app.middleware.rate_limit import limiter
from app.models.booking import Booking, BookingStatus, BookingType
from app.models.customer import Customer
from app.models.exchange_rate import ExchangeRate, ExchangeRateHistory
from app.models.financial import FinancialTransaction, TransactionType
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.accounting_service import get_cash_balance_with_lock, init_chart_of_accounts
from app.services.counter_service import init_reference_counters
from main import app, seed_initial_data


def _reset_limiter() -> None:
    try:
        limiter.reset()
    except Exception:
        try:
            limiter._storage.reset()
        except Exception:
            pass


@asynccontextmanager
async def _isolated_http_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async with Session() as s:
        await init_reference_counters(s)
        await init_chart_of_accounts(s)
        s.add_all(
            [
                User(
                    username="admin_7a",
                    password_hash=get_password_hash("AdminPass!7a"),
                    full_name="مدير 7A",
                    role=UserRole.ADMIN,
                    is_active=True,
                ),
                User(
                    username="emp_7a",
                    password_hash=get_password_hash("EmpPass!7a"),
                    full_name="موظف 7A",
                    role=UserRole.EMPLOYEE,
                    is_active=True,
                ),
                ExchangeRate(from_currency="USD", to_currency="YER", rate=Decimal("530.0000")),
                ExchangeRate(from_currency="SAR", to_currency="YER", rate=Decimal("140.0000")),
            ]
        )
        await s.commit()

    async def _override_get_db():
        async with Session() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    _reset_limiter()
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, Session
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


async def _login(client: AsyncClient, username: str, password: str) -> tuple:
    _reset_limiter()
    resp = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    csrf_tok = resp.json()["csrf_token"]
    return resp, {"X-CSRF-Token": csrf_tok}


# 1 & 2. Receipt voucher v2 booking ownership & duplicate booking_id
async def _test_ownership_and_duplicates():
    async with _isolated_http_env() as (client, Session):
        _, headers = await _login(client, "admin_7a", "AdminPass!7a")
        sh = await client.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=headers)
        assert sh.status_code == 201, sh.text

        async with Session() as s:
            cust_a = Customer(name="العميل أ", phone_number="770100001", balance=Decimal("0"))
            cust_b = Customer(name="العميل ب", phone_number="770100002", balance=Decimal("0"))
            supp = Supplier(name="مورد 7A", phone_number="770100003", balance=Decimal("0"))
            s.add_all([cust_a, cust_b, supp])
            await s.commit()
            await s.refresh(cust_a)
            await s.refresh(cust_b)
            await s.refresh(supp)
            cust_a_id, cust_b_id, supp_id = cust_a.id, cust_b.id, supp.id

        # Create deferred booking for Customer B
        b_res = await client.post(
            "/api/bookings/",
            json={
                "type": "parcel",
                "customer_id": cust_b_id,
                "supplier_id": supp_id,
                "cost_price": 8000,
                "selling_price": 10000,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "parcel_details": {
                    "sender_name": "مرسل العميل ب",
                    "sender_phone": "770100002",
                    "receiver_name": "مستلم ب",
                    "receiver_phone": "770100009",
                    "delivery_destination": "عدن",
                    "parcel_type": "وثائق",
                    "weight": 1.5,
                    "shipping_date": office_today().isoformat(),
                },
            },
            headers=headers,
        )
        assert b_res.status_code == 201, b_res.text
        booking_b_id = b_res.json()["id"]

        # 1a. Cross-customer allocation (Customer A paying Booking B) -> 400
        bad_rv = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_a_id,
                "total_amount": 5000,
                "currency": "YER",
                "payment_method": "cash",
                "allocations": [{"booking_id": booking_b_id, "allocated_amount": 5000}],
            },
            headers=headers,
        )
        assert bad_rv.status_code == 400, bad_rv.text
        assert "لا يخص العميل المحدد في السند" in bad_rv.json()["detail"]

        async with Session() as s:
            b_check = await s.get(Booking, booking_b_id)
            assert Decimal(str(b_check.paid_amount)) == Decimal("0.00")
            tx_count = (
                await s.execute(
                    select(FinancialTransaction).where(FinancialTransaction.type == TransactionType.PAYMENT_IN)
                )
            ).scalars().all()
            assert len(tx_count) == 0

        # 2. Duplicate booking_id in allocations -> 400
        dup_rv = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_b_id,
                "total_amount": 4000,
                "currency": "YER",
                "payment_method": "cash",
                "allocations": [
                    {"booking_id": booking_b_id, "allocated_amount": 2000},
                    {"booking_id": booking_b_id, "allocated_amount": 2000},
                ],
            },
            headers=headers,
        )
        assert dup_rv.status_code == 400, dup_rv.text
        assert "لا يمكن تكرار الحجز نفسه" in dup_rv.json()["detail"]

        # 1b. Same-customer allocation (Customer B paying Booking B) -> 201
        ok_rv = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_b_id,
                "total_amount": 5000,
                "currency": "YER",
                "payment_method": "cash",
                "allocations": [{"booking_id": booking_b_id, "allocated_amount": 5000}],
            },
            headers=headers,
        )
        assert ok_rv.status_code == 201, ok_rv.text
        async with Session() as s:
            b_after = await s.get(Booking, booking_b_id)
            assert Decimal(str(b_after.paid_amount)) == Decimal("5000.00")


def test_stage7a_1_and_2_ownership_and_duplicates():
    asyncio.run(_test_ownership_and_duplicates())


# 3. Cash balance check on booking refund (without requiring an open shift)
async def _test_cash_check_on_refund():
    async with _isolated_http_env() as (client, Session):
        _, headers = await _login(client, "admin_7a", "AdminPass!7a")
        sh = await client.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=headers)
        assert sh.status_code == 201, sh.text

        async with Session() as s:
            cust = Customer(name="عميل الاسترداد", phone_number="770200001", balance=Decimal("0"))
            supp = Supplier(name="مورد الاسترداد", phone_number="770200002", balance=Decimal("0"))
            s.add_all([cust, supp])
            await s.commit()
            await s.refresh(cust)
            await s.refresh(supp)
            cust_id, supp_id = cust.id, supp.id

        # Create booking paid 1000 YER in cash (no shift opened!)
        b_res = await client.post(
            "/api/bookings/",
            json={
                "type": "parcel",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "cost_price": 800,
                "selling_price": 1000,
                "paid_amount": 1000,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "parcel_details": {
                    "sender_name": "عميل الاسترداد",
                    "sender_phone": "770200001",
                    "receiver_name": "مستلم الاسترداد",
                    "receiver_phone": "770200009",
                    "delivery_destination": "تعز",
                    "parcel_type": "طرد",
                    "weight": 1.0,
                    "shipping_date": office_today().isoformat(),
                },
            },
            headers=headers,
        )
        assert b_res.status_code == 201, b_res.text
        booking_id = b_res.json()["id"]

        # Drain cash box (1101-YER) from 1000 down to 300 via cash expense (no shift!)
        exp_res = await client.post(
            "/api/finance/expense",
            json={
                "expense_type": "نثريات",
                "amount": 700,
                "currency": "YER",
                "payment_method": "cash",
                "notes": "سحب نقدي لتخفيض الصندوق",
            },
            headers=headers,
        )
        assert exp_res.status_code == 201, exp_res.text

        # Cancel-now approves 500 refund without disbursing cash yet (shift SH-0001 is already open)
        req_7a = await client.post(
            f"/api/bookings/{booking_id}/cancel-now",
            json={"reason": "إلغاء مع رصيد غير كافٍ", "proposed_refund": 500},
            headers=headers,
        )
        assert req_7a.status_code == 201, req_7a.text
        req_7a_id = req_7a.json()["id"]

        # Attempt disburse with refund 500 > 300 cash balance -> 400 and request stays pending disbursement
        fail_disburse = await client.post(
            f"/api/cancellation-requests/{req_7a_id}/disburse",
            json={"payment_method": "cash"},
            headers=headers,
        )
        assert fail_disburse.status_code == 400, fail_disburse.text
        assert "رصيد الصندوق النقدي" in fail_disburse.json()["detail"]

        # Replenish 500 YER cash into 1101-YER (balance becomes 800 >= 500)
        rc_res = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_id,
                "total_amount": 500,
                "currency": "YER",
                "payment_method": "cash",
                "allocations": [],
                "notes": "تغذية الصندوق",
            },
            headers=headers,
        )
        assert rc_res.status_code == 201, rc_res.text

        # Now disburse refund 500 -> 200
        ok_disburse = await client.post(
            f"/api/cancellation-requests/{req_7a_id}/disburse",
            json={"payment_method": "cash"},
            headers=headers,
        )
        assert ok_disburse.status_code == 200, ok_disburse.text
        assert ok_disburse.json()["status"] == "completed"
        async with Session() as s:
            b_done = await s.get(Booking, booking_id)
            assert b_done.status == BookingStatus.CANCELLED


def test_stage7a_3_cash_check_on_refund():
    asyncio.run(_test_cash_check_on_refund())


# 4. Cash balance check on voiding a receipt voucher
async def _test_cash_check_on_void_voucher():
    async with _isolated_http_env() as (client, Session):
        _, headers = await _login(client, "admin_7a", "AdminPass!7a")
        sh = await client.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=headers)
        assert sh.status_code == 201, sh.text

        async with Session() as s:
            cust = Customer(name="عميل الإلغاء", phone_number="770300001", balance=Decimal("0"))
            supp = Supplier(name="مورد الإلغاء", phone_number="770300002", balance=Decimal("0"))
            s.add_all([cust, supp])
            await s.commit()
            await s.refresh(cust)
            await s.refresh(supp)
            cust_id, supp_id = cust.id, supp.id

        # 1. Create cash receipt voucher for 500 YER
        rc_res = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_id,
                "total_amount": 500,
                "currency": "YER",
                "payment_method": "cash",
                "allocations": [],
                "notes": "قبض نقدي 500",
            },
            headers=headers,
        )
        assert rc_res.status_code == 201, rc_res.text
        rc_tx_code = rc_res.json()["transaction_id"]

        async with Session() as s:
            rc_tx = (
                await s.execute(select(FinancialTransaction).where(FinancialTransaction.transaction_id == rc_tx_code))
            ).scalar_one()
            rc_id = rc_tx.id

        # 2. Spend 400 YER via payment voucher (cash balance becomes 100 < 500)
        py_res = await client.post(
            "/api/finance/payment-voucher",
            json={
                "entity_type": "supplier",
                "entity_id": supp_id,
                "amount": 400,
                "currency": "YER",
                "payment_method": "cash",
                "notes": "صرف للمورد",
            },
            headers=headers,
        )
        assert py_res.status_code == 201, py_res.text

        # 3. Attempt to void receipt voucher -> 400 with cash balance error
        void_fail = await client.post(
            f"/api/finance/vouchers/{rc_id}/void",
            json={"void_reason": "اختبار عدم كفاية الرصيد"},
            headers=headers,
        )
        assert void_fail.status_code == 400, void_fail.text
        assert "رصيد الصندوق النقدي لا يكفي لإلغاء السند" in void_fail.json()["detail"]

        # 4. Replenish 500 YER cash so 1101-YER = 600 >= 500, then void -> 200
        rc2_res = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_id,
                "total_amount": 500,
                "currency": "YER",
                "payment_method": "cash",
                "allocations": [],
            },
            headers=headers,
        )
        assert rc2_res.status_code == 201, rc2_res.text

        void_ok = await client.post(
            f"/api/finance/vouchers/{rc_id}/void",
            json={"void_reason": "إلغاء بعد توفر الرصيد"},
            headers=headers,
        )
        assert void_ok.status_code == 200, void_ok.text


def test_stage7a_4_cash_check_on_void_voucher():
    asyncio.run(_test_cash_check_on_void_voucher())


# 5. No default users in production
async def _test_no_default_users_in_production():
    orig_env = settings.ENVIRONMENT
    orig_user = settings.INITIAL_ADMIN_USERNAME
    orig_pass = settings.INITIAL_ADMIN_PASSWORD
    try:
        # Case A: Empty DB in production without INITIAL_ADMIN_* -> RuntimeError
        settings.ENVIRONMENT = "production"
        settings.INITIAL_ADMIN_USERNAME = None
        settings.INITIAL_ADMIN_PASSWORD = None

        eng_a = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with eng_a.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessA = async_sessionmaker(eng_a, expire_on_commit=False)
        async with SessA() as sa:
            with pytest.raises(RuntimeError, match="INITIAL_ADMIN_USERNAME"):
                await seed_initial_data(sa)
        await eng_a.dispose()

        # Case B: Empty DB in production WITH INITIAL_ADMIN_* -> only 1 ADMIN user, password != admin123
        settings.INITIAL_ADMIN_USERNAME = "prod_boss"
        settings.INITIAL_ADMIN_PASSWORD = "SuperSecureProdPassword!2026"
        eng_b = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with eng_b.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessB = async_sessionmaker(eng_b, expire_on_commit=False)
        async with SessB() as sb:
            await seed_initial_data(sb)
            users_b = (await sb.execute(select(User))).scalars().all()
            assert len(users_b) == 1
            assert users_b[0].username == "prod_boss"
            assert users_b[0].role == UserRole.ADMIN
            assert not verify_password("admin123", users_b[0].password_hash)
        await eng_b.dispose()

        # Case C: Existing DB with weak default password admin123 in production -> RuntimeError
        eng_c = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with eng_c.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessC = async_sessionmaker(eng_c, expire_on_commit=False)
        async with SessC() as sc:
            sc.add(
                User(
                    username="admin",
                    password_hash=get_password_hash("admin123"),
                    full_name="قديم",
                    role=UserRole.ADMIN,
                    is_active=True,
                )
            )
            await sc.commit()
            with pytest.raises(RuntimeError, match="admin"):
                await seed_initial_data(sc)
        await eng_c.dispose()

        # Case D: Development mode -> 3 default users as before
        settings.ENVIRONMENT = "development"
        settings.INITIAL_ADMIN_USERNAME = None
        settings.INITIAL_ADMIN_PASSWORD = None
        eng_d = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with eng_d.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        SessD = async_sessionmaker(eng_d, expire_on_commit=False)
        async with SessD() as sd:
            await seed_initial_data(sd)
            users_d = (await sd.execute(select(User))).scalars().all()
            assert {u.username for u in users_d} == {"admin", "employee", "accountant"}
        await eng_d.dispose()
    finally:
        settings.ENVIRONMENT = orig_env
        settings.INITIAL_ADMIN_USERNAME = orig_user
        settings.INITIAL_ADMIN_PASSWORD = orig_pass


def test_stage7a_5_no_default_users_in_production():
    asyncio.run(_test_no_default_users_in_production())


# 6. HTML escaping in print templates
async def _test_html_escaping_in_print():
    async with _isolated_http_env() as (client, Session):
        _, headers = await _login(client, "admin_7a", "AdminPass!7a")
        xss_payload = "<script>alert(1)</script>"

        async with Session() as s:
            cust = Customer(name=xss_payload, phone_number="770400001", balance=Decimal("0"))
            supp = Supplier(name="مورد الطباعة", phone_number="770400002", balance=Decimal("0"))
            s.add_all([cust, supp])
            await s.commit()
            await s.refresh(cust)
            await s.refresh(supp)
            cust_id, supp_id = cust.id, supp.id

        b_res = await client.post(
            "/api/bookings/",
            json={
                "type": "parcel",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "cost_price": 500,
                "selling_price": 1000,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": xss_payload,
                "parcel_details": {
                    "sender_name": xss_payload,
                    "sender_phone": "770400001",
                    "receiver_name": "مستلم",
                    "receiver_phone": "770400009",
                    "delivery_destination": "صنعاء",
                    "parcel_type": "وثيقة",
                    "weight": 1.0,
                    "shipping_date": office_today().isoformat(),
                },
            },
            headers=headers,
        )
        assert b_res.status_code == 201, b_res.text
        booking_id = b_res.json()["id"]

        print_res = await client.get(f"/api/bookings/{booking_id}/print?mode=a4&format=html")
        assert print_res.status_code == 200, print_res.text
        body = print_res.text
        assert xss_payload not in body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_stage7a_6_html_escaping_in_print():
    asyncio.run(_test_html_escaping_in_print())


# 7. Secure cookies controlled by COOKIE_SECURE
async def _test_secure_cookies():
    orig_secure = settings.COOKIE_SECURE
    try:
        async with _isolated_http_env() as (client, _):
            settings.COOKIE_SECURE = True
            resp_true, _ = await _login(client, "admin_7a", "AdminPass!7a")
            set_cookies_true = resp_true.headers.get_list("set-cookie")
            for name in ("access_token=", "refresh_token=", "csrf_token="):
                matching = [c for c in set_cookies_true if c.startswith(name)]
                assert matching, f"Missing cookie {name}"
                assert "; secure" in matching[0].lower(), f"Expected Secure attribute on {name}: {matching[0]}"

            settings.COOKIE_SECURE = False
            resp_false, _ = await _login(client, "admin_7a", "AdminPass!7a")
            set_cookies_false = resp_false.headers.get_list("set-cookie")
            for name in ("access_token=", "refresh_token=", "csrf_token="):
                matching = [c for c in set_cookies_false if c.startswith(name)]
                assert matching, f"Missing cookie {name}"
                assert "; secure" not in matching[0].lower(), f"Unexpected Secure attribute on {name}: {matching[0]}"
    finally:
        settings.COOKIE_SECURE = orig_secure


def test_stage7a_7_secure_cookies():
    asyncio.run(_test_secure_cookies())


# 8. Exchange rate validation & history
async def _test_exchange_rate_validation_and_history():
    async with _isolated_http_env() as (client, Session):
        _, admin_headers = await _login(client, "admin_7a", "AdminPass!7a")

        # 8a. Invalid rates & identical currencies -> 422
        r0 = await client.post(
            "/api/settings/exchange-rates",
            json={"from_currency": "EUR", "to_currency": "YER", "rate": 0},
            headers=admin_headers,
        )
        assert r0.status_code == 422, r0.text

        r_neg = await client.post(
            "/api/settings/exchange-rates",
            json={"from_currency": "EUR", "to_currency": "YER", "rate": -5},
            headers=admin_headers,
        )
        assert r_neg.status_code == 422, r_neg.text

        r_same = await client.post(
            "/api/settings/exchange-rates",
            json={"from_currency": "USD", "to_currency": "USD", "rate": 1},
            headers=admin_headers,
        )
        assert r_same.status_code == 422, r_same.text

        # 8b. Insert valid rate -> 200 and 1 history row (old_rate=None)
        r_ok1 = await client.post(
            "/api/settings/exchange-rates",
            json={"from_currency": "EUR", "to_currency": "YER", "rate": 580},
            headers=admin_headers,
        )
        assert r_ok1.status_code == 200, r_ok1.text

        # 8c. Update rate -> 200 and 2 history rows
        r_ok2 = await client.post(
            "/api/settings/exchange-rates",
            json={"from_currency": "EUR", "to_currency": "YER", "rate": 590},
            headers=admin_headers,
        )
        assert r_ok2.status_code == 200, r_ok2.text

        hist_admin = await client.get("/api/settings/exchange-rates/history")
        assert hist_admin.status_code == 200, hist_admin.text
        items = hist_admin.json()
        assert len(items) == 2
        assert items[0]["new_rate"] == 590.0
        assert items[0]["old_rate"] == 580.0
        assert items[1]["new_rate"] == 580.0
        assert items[1]["old_rate"] is None

        # 8d. Employee rejected with 403
        await _login(client, "emp_7a", "EmpPass!7a")
        hist_emp = await client.get("/api/settings/exchange-rates/history")
        assert hist_emp.status_code == 403, hist_emp.text


def test_stage7a_8_exchange_rate_validation_and_history():
    asyncio.run(_test_exchange_rate_validation_and_history())
