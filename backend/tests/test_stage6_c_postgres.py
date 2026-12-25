"""
Stage 6-C Verification Suite (PostgreSQL / asyncpg):
1. Verify alembic upgrade head on an empty PostgreSQL schema.
2. Verify Base.metadata.create_all creates all tables cleanly on PostgreSQL (production path).
3. Verify FastAPI ASGI lifespan seeding + POST /api/auth/login + audit logs date filter.
4. Verify full shift open -> flight booking -> receipt voucher allocation -> cancel booking -> close shift.
5. Verify get_dashboard_summary, get_dashboard_alerts, and all 9 report types (strict PostgreSQL GROUP BY).
"""
import asyncio
import os
import sys
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

PG_URL = os.getenv("DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    not PG_URL.startswith("postgresql"),
    reason="Requires PostgreSQL DATABASE_URL",
)


async def _run_postgres_verification():
    # 1. Reset schema & verify Base.metadata.create_all on real PostgreSQL (production path)
    engine = create_async_engine(PG_URL, echo=False)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        from app.models import Base  # noqa: F401
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()

    # 2. Verify Alembic head & downgrade/upgrade round-trip on PostgreSQL
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", PG_URL)
    assert ScriptDirectory.from_config(alembic_cfg).get_current_head() == "e7f8a9b0c1d2"
    await asyncio.to_thread(command.stamp, alembic_cfg, "head")
    await asyncio.to_thread(command.downgrade, alembic_cfg, "-1")
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    from main import app
    from app.core.config import office_today
    from app.core.database import AsyncSessionLocal
    from app.models.booking import BookingType
    from app.models.cash_shift import ShiftStatus
    from app.models.customer import Customer
    from app.models.financial import EntityType, PaymentMethod
    from app.models.supplier import Supplier
    from app.models.user import User
    from app.schemas.booking import BookingCreate, FlightDetailCreate
    from app.schemas.cancellation_request import CancellationCancelNowCreate, CancellationDisburseRequest
    from app.schemas.financial import ReceiptVoucherCreate
    from app.api.routes.bookings import create_booking
    from app.api.routes.cancellation_requests import cancel_booking_now_admin, disburse_cancellation_request
    from app.api.routes.dashboard import get_dashboard_alerts, get_dashboard_summary
    from app.api.routes.finance import create_receipt_voucher
    from app.api.routes.reports import ReportFilter, generate_report
    from app.api.routes.settings import list_audit_logs
    from app.services.shift_service import close_shift, open_shift

    # 3. Trigger ASGI lifespan seeding & login
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            login_res = await client.post(
                "/api/auth/login",
                json={"username": "admin", "password": "admin123"},
            )
            assert login_res.status_code == 200, login_res.text

        async with AsyncSessionLocal() as db:
            admin = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
            today = office_today()
            req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={"user-agent": "pg-test"})

            # 4. Audit logs date filter
            logs = await list_audit_logs(
                limit=50,
                offset=0,
                action="LOGIN",
                table_name=None,
                date_from=today - timedelta(days=1),
                date_to=today + timedelta(days=1),
                search=None,
                current_user=admin,
                db=db,
            )
            assert len(logs) >= 1

            # 5. Open shift
            shift = await open_shift(
                db=db,
                user_id=admin.id,
                starting_balance=Decimal("10000.00"),
                starting_balance_sar=Decimal("0.00"),
                starting_balance_usd=Decimal("0.00"),
            )
            await db.commit()
            assert shift.id > 0

            # 6. Customer & Supplier + Deferred Flight Booking
            cust = Customer(name="عميل اختبار بوستجرس", phone_number="770001122", balance=Decimal("0"))
            supp = Supplier(name="مورد اختبار بوستجرس", phone_number="770003344", balance=Decimal("0"))
            db.add_all([cust, supp])
            await db.commit()
            await db.refresh(cust)
            await db.refresh(supp)

            flight = await create_booking(
                data=BookingCreate(
                    type=BookingType.FLIGHT,
                    customer_id=cust.id,
                    supplier_id=supp.id,
                    cost_price=Decimal("200.00"),
                    selling_price=Decimal("250.00"),
                    paid_amount=Decimal("0.00"),
                    currency="USD",
                    payment_method=PaymentMethod.CASH,
                    flight_details=FlightDetailCreate(
                        first_middle_name="خالد محمد علي",
                        last_name="الهمداني",
                        passenger_category="adult",
                        airline_company="اليمنية",
                        flight_number="IY600",
                        departure_airport="SAH",
                        arrival_airport="CAI",
                        departure_date=today + timedelta(days=1),
                        departure_time=time(10, 30),
                        passenger_phone="770001122",
                        passport_number="P1234567",
                        birth_date=date(1990, 5, 5),
                        birth_place="صنعاء",
                    ),
                ),
                request=req,
                current_user=admin,
                db=db,
            )
            assert flight.id > 0

            # 7. Receipt voucher with booking allocation
            rv = await create_receipt_voucher(
                data=ReceiptVoucherCreate(
                    entity_type=EntityType.CUSTOMER,
                    entity_id=cust.id,
                    amount=Decimal("100.00"),
                    currency="USD",
                    payment_method=PaymentMethod.CASH,
                    booking_id=flight.id,
                    notes="دفعة تخصيص اختبار PG",
                ),
                request=req,
                current_user=admin,
                db=db,
            )
            assert rv["transaction_id"].startswith("RC-")

            # 8. Cancel booking via Stage 7-C3 workflow (cancel-now + disburse)
            cr_pg_init = await cancel_booking_now_admin(
                flight.id,
                CancellationCancelNowCreate(
                    reason="اختبار PG",
                    proposed_refund=Decimal("80.00"),
                ),
                req,
                admin,
                db,
            )
            disb_pg_init = await disburse_cancellation_request(
                cr_pg_init.id,
                CancellationDisburseRequest(payment_method=PaymentMethod.CASH),
                req,
                admin,
                db,
            )
            assert disb_pg_init.status.value == "completed"

            # 9. Close shift
            closed = await close_shift(
                db=db,
                shift_id=shift.id,
                user_id=admin.id,
                actual_cash=Decimal("10000.00"),
                actual_cash_sar=Decimal("0.00"),
                actual_cash_usd=Decimal("20.00"),
            )
            await db.commit()
            assert closed.status == ShiftStatus.CLOSED

            # 10. Dashboard summary & alerts
            summary = await get_dashboard_summary(current_user=admin, db=db)
            alerts = await get_dashboard_alerts(current_user=admin, db=db)
            assert summary is not None
            assert isinstance(alerts, list)

            # 11. All 9 report types (strict PostgreSQL GROUP BY verification)
            report_types = [
                "bookings_detailed",
                "revenue",
                "expenses",
                "profit_loss",
                "debts",
                "employee_performance",
                "cash_flow",
                "daily_reconciliation",
                "passport_tracking",
            ]
            for rt in report_types:
                res = await generate_report(
                    filters=ReportFilter(
                        report_type=rt,
                        start_date=today - timedelta(days=7),
                        end_date=today + timedelta(days=7),
                    ),
                    current_user=admin,
                    db=db,
                )
                assert res is not None, f"Report {rt} returned None"

            # 12. Stage 7-A PostgreSQL checks (1: booking ownership, 2: duplicate booking_id, 8: FX validation + history)
            from app.middleware.rate_limit import limiter
            try:
                limiter.reset()
            except Exception:
                pass
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as pg_client:
                adm_login = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": "admin123"},
                )
                assert adm_login.status_code == 200, adm_login.text
                adm_headers = {"X-CSRF-Token": adm_login.json()["csrf_token"]}

                supp_id = supp.id
                cust_pg_a = Customer(name="عميل بوستجرس أ", phone_number="770991101", balance=Decimal("0"))
                cust_pg_b = Customer(name="عميل بوستجرس ب", phone_number="770991102", balance=Decimal("0"))
                db.add_all([cust_pg_a, cust_pg_b])
                await db.commit()
                await db.refresh(cust_pg_a)
                await db.refresh(cust_pg_b)
                cust_pg_a_id = cust_pg_a.id
                cust_pg_b_id = cust_pg_b.id

                b_pg_res = await pg_client.post(
                    "/api/bookings/",
                    json={
                        "type": "parcel",
                        "customer_id": cust_pg_b_id,
                        "supplier_id": supp_id,
                        "cost_price": 800,
                        "selling_price": 1000,
                        "paid_amount": 0,
                        "currency": "YER",
                        "payment_method": "cash",
                        "use_credit_balance": False,
                        "parcel_details": {
                            "sender_name": "عميل بوستجرس ب",
                            "sender_phone": "770991102",
                            "receiver_name": "مستلم بوستجرس",
                            "receiver_phone": "770991109",
                            "delivery_destination": "عدن",
                            "parcel_type": "وثيقة",
                            "weight": 1.0,
                            "shipping_date": today.isoformat(),
                        },
                    },
                    headers=adm_headers,
                )
                assert b_pg_res.status_code == 201, b_pg_res.text
                b_pg_id = b_pg_res.json()["id"]

                # Open shift for admin on PostgreSQL (after previous shift was closed)
                open_sh_pg = await pg_client.post(
                    "/api/finance/shifts/open",
                    json={"starting_balance": 100, "starting_balance_sar": 0, "starting_balance_usd": 0},
                    headers=adm_headers,
                )
                assert open_sh_pg.status_code == 201, open_sh_pg.text
                pg_shift_id = open_sh_pg.json()["shift_id"]

                # Test 1: Cross-customer allocation -> 400
                cross_res = await pg_client.post(
                    "/api/finance/receipt-voucher/v2",
                    json={
                        "entity_type": "customer",
                        "entity_id": cust_pg_a.id,
                        "total_amount": 500,
                        "currency": "YER",
                        "payment_method": "cash",
                        "allocations": [{"booking_id": b_pg_id, "allocated_amount": 500}],
                    },
                    headers=adm_headers,
                )
                assert cross_res.status_code == 400, cross_res.text

                # Test 2: Duplicate booking_id -> 400
                dup_res = await pg_client.post(
                    "/api/finance/receipt-voucher/v2",
                    json={
                        "entity_type": "customer",
                        "entity_id": cust_pg_b.id,
                        "total_amount": 400,
                        "currency": "YER",
                        "payment_method": "cash",
                        "allocations": [
                            {"booking_id": b_pg_id, "allocated_amount": 200},
                            {"booking_id": b_pg_id, "allocated_amount": 200},
                        ],
                    },
                    headers=adm_headers,
                )
                assert dup_res.status_code == 400, dup_res.text

                # Test 1 success: Same customer -> 201 (exercises real PostgreSQL FOR UPDATE locks)
                ok_pg_rv = await pg_client.post(
                    "/api/finance/receipt-voucher/v2",
                    json={
                        "entity_type": "customer",
                        "entity_id": cust_pg_b.id,
                        "total_amount": 500,
                        "currency": "YER",
                        "payment_method": "cash",
                        "allocations": [{"booking_id": b_pg_id, "allocated_amount": 500}],
                    },
                    headers=adm_headers,
                )
                assert ok_pg_rv.status_code == 201, ok_pg_rv.text

                # Test 8: FX validation & ExchangeRateHistory on PostgreSQL
                bad_fx = await pg_client.post(
                    "/api/settings/exchange-rates",
                    json={"from_currency": "EUR", "to_currency": "YER", "rate": 0},
                    headers=adm_headers,
                )
                assert bad_fx.status_code == 422, bad_fx.text

                fx_1 = await pg_client.post(
                    "/api/settings/exchange-rates",
                    json={"from_currency": "EUR", "to_currency": "YER", "rate": 580},
                    headers=adm_headers,
                )
                assert fx_1.status_code == 200, fx_1.text

                fx_2 = await pg_client.post(
                    "/api/settings/exchange-rates",
                    json={"from_currency": "EUR", "to_currency": "YER", "rate": 590},
                    headers=adm_headers,
                )
                assert fx_2.status_code == 200, fx_2.text

                hist_pg = await pg_client.get("/api/settings/exchange-rates/history")
                assert hist_pg.status_code == 200, hist_pg.text
                assert len(hist_pg.json()) >= 2

                emp_login = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "employee", "password": "employee123"},
                )
                assert emp_login.status_code == 200, emp_login.text
                hist_pg_emp = await pg_client.get("/api/settings/exchange-rates/history")
                assert hist_pg_emp.status_code == 403, hist_pg_emp.text

                # Re-login as admin because emp_login replaced session cookies on pg_client
                adm_login2 = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": "admin123"},
                )
                assert adm_login2.status_code == 200, adm_login2.text
                adm_headers = {"X-CSRF-Token": adm_login2.json()["csrf_token"]}

                # Stage 7-C1 on PostgreSQL: Partial unique index + main-box funding on close
                from sqlalchemy.exc import IntegrityError
                from app.models.cash_shift import CashShift
                admin_id = admin.id
                dup_shift = CashShift(
                    shift_number="SH-PG-DUP-01",
                    user_id=admin_id,
                    starting_balance=Decimal("0.0000"),
                    status=ShiftStatus.OPEN,
                )
                db.add(dup_shift)
                pg_dup_failed = False
                try:
                    await db.flush()
                except IntegrityError:
                    pg_dup_failed = True
                    await db.rollback()
                assert pg_dup_failed, "PostgreSQL partial unique index uq_cash_shift_one_open_per_user did not reject duplicate open shift"

                # Expense > shift starting+in (close first shift leaving 500 in 1101-YER, open fresh shift with 0, spend 200)
                pg_close_1 = await pg_client.post(
                    "/api/finance/shifts/close",
                    json={"shift_id": pg_shift_id, "actual_cash": 600, "actual_cash_sar": 0, "actual_cash_usd": 0},
                    headers=adm_headers,
                )
                assert pg_close_1.status_code == 200, pg_close_1.text

                open_sh_pg2 = await pg_client.post(
                    "/api/finance/shifts/open",
                    json={"starting_balance": 0, "starting_balance_sar": 0, "starting_balance_usd": 0},
                    headers=adm_headers,
                )
                assert open_sh_pg2.status_code == 201, open_sh_pg2.text
                pg_shift_id2 = open_sh_pg2.json()["shift_id"]

                pg_exp = await pg_client.post(
                    "/api/finance/expense",
                    json={
                        "expense_type": "اختبار تمويل الصندوق",
                        "amount": 200,
                        "currency": "YER",
                        "payment_method": "cash",
                        "transaction_date": today.isoformat(),
                    },
                    headers=adm_headers,
                )
                assert pg_exp.status_code == 201, pg_exp.text
                pg_close = await pg_client.post(
                    "/api/finance/shifts/close",
                    json={"shift_id": pg_shift_id2, "actual_cash": 0, "actual_cash_sar": 0, "actual_cash_usd": 0},
                    headers=adm_headers,
                )
                assert pg_close.status_code == 200, pg_close.text
                pg_yer = pg_close.json()["balances_by_currency"]["YER"]
                assert pg_yer["main_box_funding"] == 200.0
                assert pg_yer["expected_cash"] == 0.0
                assert pg_yer["difference"] == 0.0

                # Re-opening after close succeeds on PostgreSQL
                reopen_pg = await pg_client.post(
                    "/api/finance/shifts/open",
                    json={"starting_balance": 0, "starting_balance_sar": 0, "starting_balance_usd": 0},
                    headers=adm_headers,
                )
                assert reopen_pg.status_code == 201, reopen_pg.text

                # Stage 7-C2 on PostgreSQL: Cross-employee postpone + financial reroute within/after 24h
                from datetime import datetime, timezone
                from app.models.booking import Booking as PgBooking

                # Admin created b_pg_id above; employee logs in and views via /by-ticket, postpones, and reroutes
                emp_login_c2 = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "employee", "password": "employee123"},
                )
                assert emp_login_c2.status_code == 200, emp_login_c2.text
                emp_headers_c2 = {"X-CSRF-Token": emp_login_c2.json()["csrf_token"]}

                b_pg_ticket = b_pg_res.json()["ticket_number"]
                by_t_res = await pg_client.get(f"/api/bookings/by-ticket/{b_pg_ticket}")
                assert by_t_res.status_code == 200, by_t_res.text
                assert "cost_price" not in by_t_res.json()

                # Cross-employee postpone by employee on admin's booking
                pp_pg = await pg_client.post(
                    f"/api/bookings/{b_pg_id}/postpone",
                    json={
                        "new_travel_date": (today + timedelta(days=3)).isoformat(),
                        "reason": "تأجيل مشترك في بوستجرس",
                    },
                    headers=emp_headers_c2,
                )
                assert pp_pg.status_code == 200, pp_pg.text

                # Cross-employee financial reroute within 24h with reason >= 5 chars
                rr_pg_in24 = await pg_client.post(
                    f"/api/bookings/{b_pg_id}/reroute",
                    json={
                        "new_destination": "المكلا",
                        "price_difference": 150,
                        "reason": "تعديل مسار وفرق سعر ضمن 24 ساعة",
                    },
                    headers=emp_headers_c2,
                )
                assert rr_pg_in24.status_code == 200, rr_pg_in24.text

                # Age booking > 24h directly on PostgreSQL
                pg_booking_row = (await db.execute(select(PgBooking).where(PgBooking.id == b_pg_id))).scalar_one()
                pg_booking_row.created_at = datetime.now(timezone.utc) - timedelta(hours=30)
                await db.commit()

                # Employee financial reroute after 24h -> 403
                rr_pg_over24_emp = await pg_client.post(
                    f"/api/bookings/{b_pg_id}/reroute",
                    json={
                        "new_destination": "سيئون",
                        "price_difference": 100,
                        "reason": "محاولة تعديل مالي بعد 24 ساعة",
                    },
                    headers=emp_headers_c2,
                )
                assert rr_pg_over24_emp.status_code == 403, rr_pg_over24_emp.text

                # Stage 7-C2.5 setup: employee creates booking with cost_price=0
                b_pg_cost_res = await pg_client.post(
                    "/api/bookings/",
                    json={
                        "type": "parcel",
                        "customer_id": cust_pg_b_id,
                        "cost_price": 0,
                        "selling_price": 600,
                        "paid_amount": 0,
                        "currency": "YER",
                        "payment_method": "cash",
                        "use_credit_balance": False,
                        "parcel_details": {
                            "sender_name": "عميل بوستجرس ب",
                            "sender_phone": "770991102",
                            "receiver_name": "مستلم 7C25",
                            "receiver_phone": "770991199",
                            "delivery_destination": "تعز",
                            "parcel_type": "طرد",
                            "weight": 1.0,
                            "shipping_date": today.isoformat(),
                        },
                    },
                    headers=emp_headers_c2,
                )
                assert b_pg_cost_res.status_code == 201, b_pg_cost_res.text
                b_pg_cost_id = b_pg_cost_res.json()["id"]

                # Accountant financial reroute after 24h -> 200 (re-login to refresh CSRF)
                acc_login_c2 = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "accountant", "password": "accountant123"},
                )
                assert acc_login_c2.status_code == 200, acc_login_c2.text
                acc_headers_c2 = {"X-CSRF-Token": acc_login_c2.json()["csrf_token"]}

                rr_pg_over24_acc = await pg_client.post(
                    f"/api/bookings/{b_pg_id}/reroute",
                    json={
                        "new_destination": "سيئون",
                        "price_difference": 100,
                        "reason": "اعتماد المحاسب بعد 24 ساعة",
                    },
                    headers=acc_headers_c2,
                )
                assert rr_pg_over24_acc.status_code == 200, rr_pg_over24_acc.text

                # Stage 7-C2.5 on PostgreSQL: /costing + pending_costing filter
                pend_res = await pg_client.get("/api/bookings/search?pending_costing=true")
                assert pend_res.status_code == 200, pend_res.text
                assert any(i["id"] == b_pg_cost_id for i in pend_res.json()["items"])

                cost_patch = await pg_client.patch(
                    f"/api/bookings/{b_pg_cost_id}/costing",
                    json={
                        "cost_price": 450,
                        "supplier_id": supp_id,
                        "reason": "اعتماد تكلفة الطرد في بوستجرس",
                    },
                    headers=acc_headers_c2,
                )
                assert cost_patch.status_code == 200, cost_patch.text
                assert float(cost_patch.json()["cost_price"]) == 450.0

                pend_after = await pg_client.get("/api/bookings/search?pending_costing=true")
                assert pend_after.status_code == 200
                assert not any(i["id"] == b_pg_cost_id for i in pend_after.json()["items"])

                # Stage 7-C3 on PostgreSQL: Submit (employee) -> Approve (accountant) -> Disburse (admin with open shift) + unique open index
                adm_login_c3_pre = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": "admin123"},
                )
                assert adm_login_c3_pre.status_code == 200, adm_login_c3_pre.text
                adm_headers_c3_pre = {"X-CSRF-Token": adm_login_c3_pre.json()["csrf_token"]}

                b_pg_c3_res = await pg_client.post(
                    "/api/bookings/",
                    json={
                        "type": "parcel",
                        "customer_id": cust_pg_b_id,
                        "supplier_id": supp_id,
                        "cost_price": 200,
                        "selling_price": 400,
                        "paid_amount": 400,
                        "currency": "YER",
                        "payment_method": "cash",
                        "use_credit_balance": False,
                        "parcel_details": {
                            "sender_name": "عميل بوستجرس ب",
                            "sender_phone": "770991102",
                            "receiver_name": "مستلم 7C3",
                            "receiver_phone": "770991188",
                            "delivery_destination": "إب",
                            "parcel_type": "طرد",
                            "weight": 1.0,
                            "shipping_date": today.isoformat(),
                        },
                    },
                    headers=adm_headers_c3_pre,
                )
                assert b_pg_c3_res.status_code == 201, b_pg_c3_res.text
                b_pg_c3_id = b_pg_c3_res.json()["id"]

                # Re-login employee to submit cancellation request
                emp_login_c3 = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "employee", "password": "employee123"},
                )
                assert emp_login_c3.status_code == 200, emp_login_c3.text
                emp_headers_c3 = {"X-CSRF-Token": emp_login_c3.json()["csrf_token"]}

                cr_pg_res = await pg_client.post(
                    f"/api/bookings/{b_pg_c3_id}/cancellation-requests",
                    json={"reason": "طلب إلغاء لاختبار بوستجرس", "proposed_refund": 350},
                    headers=emp_headers_c3,
                )
                assert cr_pg_res.status_code == 201, cr_pg_res.text
                cr_pg_id = cr_pg_res.json()["id"]

                # Duplicate open request rejected (unique partial index / guard) -> 400
                cr_pg_dup = await pg_client.post(
                    f"/api/bookings/{b_pg_c3_id}/cancellation-requests",
                    json={"reason": "محاولة طلب ثانٍ مكرر", "proposed_refund": 350},
                    headers=emp_headers_c3,
                )
                assert cr_pg_dup.status_code == 400

                # Re-login accountant to approve
                acc_login_c3 = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "accountant", "password": "accountant123"},
                )
                assert acc_login_c3.status_code == 200, acc_login_c3.text
                acc_headers_c3 = {"X-CSRF-Token": acc_login_c3.json()["csrf_token"]}

                cr_pg_app = await pg_client.post(
                    f"/api/cancellation-requests/{cr_pg_id}/approve",
                    json={},
                    headers=acc_headers_c3,
                )
                assert cr_pg_app.status_code == 200, cr_pg_app.text
                assert cr_pg_app.json()["status"] == "approved_pending_disbursement"

                # Re-login admin (who has open shift reopen_pg) to disburse
                adm_login_c3 = await pg_client.post(
                    "/api/auth/login",
                    json={"username": "admin", "password": "admin123"},
                )
                assert adm_login_c3.status_code == 200, adm_login_c3.text
                adm_headers_c3 = {"X-CSRF-Token": adm_login_c3.json()["csrf_token"]}

                cr_pg_disb = await pg_client.post(
                    f"/api/cancellation-requests/{cr_pg_id}/disburse",
                    json={"payment_method": "cash"},
                    headers=adm_headers_c3,
                )
                assert cr_pg_disb.status_code == 200, cr_pg_disb.text
                assert cr_pg_disb.json()["status"] == "completed"


def test_stage_6c_postgresql_full_verification():
    asyncio.run(_run_postgres_verification())

    # Stage 7-C3.1: اختبار سكربت الترحيل التلقائي على PostgreSQL الفعلي (خارج حلقة asyncio)
    pg_url = os.getenv("TEST_POSTGRES_URL")
    if not pg_url:
        return

    from scripts.migrate_on_start import TARGET_HEAD_REVISION, run_migrations_on_start

    async def _prepare_unstamped_missing_cols() -> None:
        eng = create_async_engine(pg_url, echo=False)
        try:
            async with eng.begin() as conn:
                await conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
                await conn.execute(text("ALTER TABLE bookings DROP COLUMN IF EXISTS last_modified_at"))
                await conn.execute(text("ALTER TABLE bookings DROP COLUMN IF EXISTS last_modified_by"))
        finally:
            await eng.dispose()

    async def _verify_restored() -> tuple[list[str], set[str]]:
        eng = create_async_engine(pg_url, echo=False)
        try:
            async with eng.connect() as conn:
                revs = [r[0] for r in (await conn.execute(text("SELECT version_num FROM alembic_version"))).fetchall()]
                cols_rows = await conn.execute(
                    text("SELECT column_name FROM information_schema.columns WHERE table_name = 'bookings'")
                )
                cols = {r[0] for r in cols_rows.fetchall()}
                return revs, cols
        finally:
            await eng.dispose()

    asyncio.run(_prepare_unstamped_missing_cols())
    result = run_migrations_on_start(pg_url, backup=False)
    assert result["baseline"] == "c5d6e7f8a9b0", f"Expected baseline c5d6e7f8a9b0, got {result}"
    assert result["head"] == TARGET_HEAD_REVISION
    revs, cols = asyncio.run(_verify_restored())
    assert revs == [TARGET_HEAD_REVISION], f"Unexpected alembic_version on PG: {revs}"
    assert "last_modified_by" in cols and "last_modified_at" in cols
