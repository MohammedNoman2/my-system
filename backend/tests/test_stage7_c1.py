"""
اختبارات المرحلة 7-C1:
1. الوردية المفتوحة إلزامية لجميع الأدوار (موظف/محاسب/مدير) ولكل القنوات عند وجود حركة مالية، دون أثر عند الرفض.
2. بعد فتح الوردية تنجح العمليات وترتبط بـ shift_id حتى لغير النقد.
3. الحجز بدون مدفوع وإلغاء السند (void) ينجحان بلا وردية.
4. وردية واحدة مفتوحة لكل مستخدم (400 من الواجهة + IntegrityError من قاعدة البيانات)، وتُقبل جديدة بعد الإغلاق، ومستخدمان يفتحان معاً.
5. إغلاق الوردية مع تمويل الصندوق الرئيسي (main_box_funding, expected_cash, refunds_out) والحالة العادية.
6. نقطة ملخص الوردية GET /api/finance/shifts/{id}/summary وصلاحياتها للمفتوحة والمغلقة.
7. تنبيه الوردية القديمة stale = true دون منع العمل.
"""
import asyncio
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.middleware.rate_limit import limiter
from app.models.accounting import JournalEntry
from app.models.booking import Booking
from app.models.cash_shift import CashShift, ShiftStatus
from app.models.customer import Customer
from app.models.exchange_rate import ExchangeRate
from app.models.financial import FinancialTransaction
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.accounting_service import init_chart_of_accounts
from main import app


@asynccontextmanager
async def _isolated_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    Session = async_sessionmaker(engine, expire_on_commit=False)

    async def _override_get_db():
        async with Session() as s:
            yield s

    async with Session() as s:
        await init_chart_of_accounts(s)
        s.add_all(
            [
                ExchangeRate(from_currency="USD", to_currency="YER", rate=Decimal("533.0000")),
                ExchangeRate(from_currency="SAR", to_currency="YER", rate=Decimal("140.0000")),
                User(
                    username="adm_7c1",
                    password_hash=get_password_hash("AdmPass!7c1"),
                    full_name="مدير 7C1",
                    role=UserRole.ADMIN,
                    is_active=True,
                ),
                User(
                    username="acc_7c1",
                    password_hash=get_password_hash("AccPass!7c1"),
                    full_name="محاسب 7C1",
                    role=UserRole.ACCOUNTANT,
                    is_active=True,
                ),
                User(
                    username="emp1_7c1",
                    password_hash=get_password_hash("Emp1Pass!7c1"),
                    full_name="موظف1 7C1",
                    role=UserRole.EMPLOYEE,
                    is_active=True,
                ),
                User(
                    username="emp2_7c1",
                    password_hash=get_password_hash("Emp2Pass!7c1"),
                    full_name="موظف2 7C1",
                    role=UserRole.EMPLOYEE,
                    is_active=True,
                ),
                Customer(name="عميل اختبار 7C1", phone_number="770123771", balance=Decimal("0")),
                Supplier(name="مورد اختبار 7C1", phone_number="770123770", service_type="عام", balance=Decimal("0")),
            ]
        )
        await s.commit()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        limiter.reset()
    except Exception:
        pass

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, Session
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()


async def _login(client: AsyncClient, username: str, password: str) -> dict:
    try:
        limiter.reset()
    except Exception:
        pass
    res = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": res.json()["csrf_token"]}


async def _counts(Session):
    async with Session() as s:
        ft = (await s.execute(select(func.count(FinancialTransaction.id)))).scalar_one()
        je = (await s.execute(select(func.count(JournalEntry.id)))).scalar_one()
        bk = (await s.execute(select(func.count(Booking.id)))).scalar_one()
        return ft, je, bk


async def _run_7c1_tests():
    async with _isolated_env() as (client, Session):
        async with Session() as s:
            cust_id = (await s.execute(select(Customer.id).limit(1))).scalar_one()
            supp_id = (await s.execute(select(Supplier.id).limit(1))).scalar_one()
            adm_id = (await s.execute(select(User.id).where(User.username == "adm_7c1"))).scalar_one()
            emp1_id = (await s.execute(select(User.id).where(User.username == "emp1_7c1"))).scalar_one()

        today_str = date.today().isoformat()

        # ── 1) جميع الأدوار بلا وردية: رفض 400 دون كتابة أي حركة أو قيد أو حجز ──
        for uname, upass, can_book, can_pay_exp in [
            ("emp1_7c1", "Emp1Pass!7c1", True, True),
            ("acc_7c1", "AccPass!7c1", False, True),
            ("adm_7c1", "AdmPass!7c1", True, True),
        ]:
            hdr = await _login(client, uname, upass)
            c_before = await _counts(Session)

            for pm in ("cash", "bank_transfer"):
                r_rv = await client.post(
                    "/api/finance/receipt-voucher",
                    json={
                        "entity_type": "customer",
                        "entity_id": cust_id,
                        "amount": 1000,
                        "currency": "YER",
                        "payment_method": pm,
                        "transaction_date": today_str,
                    },
                    headers=hdr,
                )
                assert r_rv.status_code == 400, r_rv.text
                assert "لا توجد وردية مفتوحة" in r_rv.json()["detail"]

            r_rv2 = await client.post(
                "/api/finance/receipt-voucher/v2",
                json={
                    "entity_type": "customer",
                    "entity_id": cust_id,
                    "total_amount": 1000,
                    "currency": "YER",
                    "payment_method": "bank_transfer",
                    "allocations": [],
                },
                headers=hdr,
            )
            assert r_rv2.status_code == 400
            assert "لا توجد وردية مفتوحة" in r_rv2.json()["detail"]

            if can_pay_exp:
                r_py = await client.post(
                    "/api/finance/payment-voucher",
                    json={
                        "entity_type": "supplier",
                        "entity_id": supp_id,
                        "amount": 500,
                        "currency": "YER",
                        "payment_method": "bank_transfer",
                        "transaction_date": today_str,
                    },
                    headers=hdr,
                )
                assert r_py.status_code == 400
                assert "لا توجد وردية مفتوحة" in r_py.json()["detail"]

                r_ex = await client.post(
                    "/api/finance/expense",
                    json={
                        "expense_type": "نثريات",
                        "amount": 300,
                        "currency": "YER",
                        "payment_method": "bank_transfer",
                        "transaction_date": today_str,
                    },
                    headers=hdr,
                )
                assert r_ex.status_code == 400
                assert "لا توجد وردية مفتوحة" in r_ex.json()["detail"]

            if can_book:
                for pm in ("cash", "bank_transfer"):
                    r_bk = await client.post(
                        "/api/bookings/",
                        json={
                            "type": "parcel",
                            "customer_id": cust_id,
                            "supplier_id": supp_id,
                            "cost_price": 500,
                            "selling_price": 1000,
                            "paid_amount": 500,
                            "currency": "YER",
                            "payment_method": pm,
                            "use_credit_balance": False,
                            "parcel_details": {
                                "sender_name": "عميل اختبار 7C1",
                                "sender_phone": "770123771",
                                "receiver_name": "مستلم",
                                "receiver_phone": "770123779",
                                "delivery_destination": "عدن",
                                "parcel_type": "طرد",
                                "weight": 1.0,
                                "shipping_date": today_str,
                            },
                        },
                        headers=hdr,
                    )
                    assert r_bk.status_code == 400, r_bk.text
                    assert "لا توجد وردية مفتوحة" in r_bk.json()["detail"]

            c_after = await _counts(Session)
            assert c_after == c_before, f"تمت كتابة سجلات رغم رفض الوردية للدور {uname}: {c_before} -> {c_after}"

        # ── 3) إنشاء حجز بلا مدفوع (paid_amount=0) ينجح بلا وردية ──
        adm_hdr = await _login(client, "adm_7c1", "AdmPass!7c1")
        r_zero_bk = await client.post(
            "/api/bookings/",
            json={
                "type": "parcel",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "cost_price": 400,
                "selling_price": 900,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "parcel_details": {
                    "sender_name": "عميل اختبار 7C1",
                    "sender_phone": "770123771",
                    "receiver_name": "مستلم آجل",
                    "receiver_phone": "770123778",
                    "delivery_destination": "تعز",
                    "parcel_type": "وثيقة",
                    "weight": 0.5,
                    "shipping_date": today_str,
                },
            },
            headers=adm_hdr,
        )
        assert r_zero_bk.status_code == 201, r_zero_bk.text

        # إلغاء حجز باسترداد > 0 بلا وردية -> 400 دون تغيير حالة الحجز
        # أولاً نفتح وردية للمدير لإنشاء حجز مدفوع، ثم نغلقها، ثم نحاول إلغاءه باسترداد بلا وردية
        sh_tmp = await client.post("/api/finance/shifts/open", json={"starting_balance": 5000}, headers=adm_hdr)
        assert sh_tmp.status_code == 201
        sh_tmp_id = sh_tmp.json()["shift_id"]

        r_paid_bk = await client.post(
            "/api/bookings/",
            json={
                "type": "parcel",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "cost_price": 1000,
                "selling_price": 2000,
                "paid_amount": 2000,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "parcel_details": {
                    "sender_name": "عميل اختبار 7C1",
                    "sender_phone": "770123771",
                    "receiver_name": "مستلم مدفوع",
                    "receiver_phone": "770123777",
                    "delivery_destination": "إب",
                    "parcel_type": "طرد",
                    "weight": 2.0,
                    "shipping_date": today_str,
                },
            },
            headers=adm_hdr,
        )
        assert r_paid_bk.status_code == 201
        paid_bk_id = r_paid_bk.json()["id"]

        # أيضاً سند بنكي مرتبط بـ shift_id رغم كونه bank_transfer (البند 2)
        r_bank_rv = await client.post(
            "/api/finance/receipt-voucher/v2",
            json={
                "entity_type": "customer",
                "entity_id": cust_id,
                "total_amount": 1500,
                "currency": "YER",
                "payment_method": "bank_transfer",
                "allocations": [],
            },
            headers=adm_hdr,
        )
        assert r_bank_rv.status_code == 201
        bank_rc_id_str = r_bank_rv.json()["transaction_id"]
        async with Session() as s:
            bank_tx = (
                await s.execute(
                    select(FinancialTransaction).where(FinancialTransaction.transaction_id == bank_rc_id_str)
                )
            ).scalar_one()
            assert bank_tx.shift_id == sh_tmp_id
            bank_tx_pk = bank_tx.id

        # إغلاق وردية المدير
        r_cl_tmp = await client.post(
            "/api/finance/shifts/close",
            json={"shift_id": sh_tmp_id, "actual_cash": 7000, "actual_cash_sar": 0, "actual_cash_usd": 0},
            headers=adm_hdr,
        )
        assert r_cl_tmp.status_code == 200
        # الحالة العادية (موجبة): 5000 + 2000 = 7000 (لا يشمل البنك 1500)، والتمويل 0
        yer_cl = r_cl_tmp.json()["balances_by_currency"]["YER"]
        assert yer_cl["ending_system"] == 7000.0
        assert yer_cl["main_box_funding"] == 0.0
        assert yer_cl["difference"] == 0.0

        # اعتماد طلب الإلغاء بمبلغ مسترد 1500 بدون وردية ينجح (الاعتماد لا يشترط وردية)، ثم محاولة الصرف بلا وردية -> 400
        r_cancel_now = await client.post(
            f"/api/bookings/{paid_bk_id}/cancel-now",
            json={"reason": "استرداد بتمويل الصندوق الرئيسي", "proposed_refund": 1500},
            headers=adm_hdr,
        )
        assert r_cancel_now.status_code == 201, r_cancel_now.text
        cr_7c1_id = r_cancel_now.json()["id"]

        r_disb_no_sh = await client.post(
            f"/api/cancellation-requests/{cr_7c1_id}/disburse",
            json={"payment_method": "cash"},
            headers=adm_hdr,
        )
        assert r_disb_no_sh.status_code == 400
        assert "لا توجد وردية مفتوحة" in r_disb_no_sh.json()["detail"]

        # إلغاء السند (void_voucher) ينجح بلا وردية!
        r_void_no_sh = await client.post(
            f"/api/finance/vouchers/{bank_tx_pk}/void",
            json={"void_reason": "إلغاء اختباري بدون وردية"},
            headers=adm_hdr,
        )
        assert r_void_no_sh.status_code == 200, r_void_no_sh.text

        # ── 4) وردية واحدة مفتوحة لكل مستخدم + IntegrityError + مستخدمان مختلفان ──
        emp1_hdr = await _login(client, "emp1_7c1", "Emp1Pass!7c1")
        sh_emp1 = await client.post("/api/finance/shifts/open", json={"starting_balance": 100}, headers=emp1_hdr)
        assert sh_emp1.status_code == 201
        sh_emp1_id = sh_emp1.json()["shift_id"]

        # وردية ثانية لنفس الموظف عبر API -> 400
        sh_emp1_dup = await client.post("/api/finance/shifts/open", json={"starting_balance": 100}, headers=emp1_hdr)
        assert sh_emp1_dup.status_code == 400

        # إدراج ثانٍ مباشر في قاعدة البيانات -> IntegrityError (الفهرس الفريد الجزئي)
        async with Session() as s:
            s.add(
                CashShift(
                    shift_number="SH-DIRECT-DUP",
                    user_id=emp1_id,
                    starting_balance=Decimal("0"),
                    status=ShiftStatus.OPEN,
                )
            )
            hit_integrity = False
            try:
                await s.commit()
            except IntegrityError:
                hit_integrity = True
                await s.rollback()
            assert hit_integrity, "الفهرس الفريد الجزئي لم يرفض ورديتين مفتوحتين للمستخدم نفسه"

        # مستخدم آخر يفتح وردية في نفس الوقت بنجاح
        emp2_hdr = await _login(client, "emp2_7c1", "Emp2Pass!7c1")
        sh_emp2 = await client.post("/api/finance/shifts/open", json={"starting_balance": 200}, headers=emp2_hdr)
        assert sh_emp2.status_code == 201

        # ── 5) تمويل الصندوق الرئيسي (استرداد يفوق نقد الوردية) ──
        # نفتح وردية للمدير بعهدة 0 ونلغي الحجز المدفوع بمبلغ مسترد 1500 (أقل من 2000 الموجودة في الصندوق الرئيسي)
        adm_hdr = await _login(client, "adm_7c1", "AdmPass!7c1")
        sh_adm2 = await client.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=adm_hdr)
        assert sh_adm2.status_code == 201
        sh_adm2_id = sh_adm2.json()["shift_id"]

        r_cancel_ok = await client.post(
            f"/api/cancellation-requests/{cr_7c1_id}/disburse",
            json={"payment_method": "cash"},
            headers=adm_hdr,
        )
        assert r_cancel_ok.status_code == 200, r_cancel_ok.text

        r_active_adm = await client.get("/api/finance/shifts/active")
        assert r_active_adm.status_code == 200
        adm_yer_active = r_active_adm.json()["shift"]["balances_by_currency"]["YER"]
        assert adm_yer_active["refunds_out"] == 1500.0
        assert adm_yer_active["main_box_funding"] == 1500.0
        assert adm_yer_active["expected_cash"] == 0.0

        r_close_adm2 = await client.post(
            "/api/finance/shifts/close",
            json={"shift_id": sh_adm2_id, "actual_cash": 0, "actual_cash_sar": 0, "actual_cash_usd": 0},
            headers=adm_hdr,
        )
        assert r_close_adm2.status_code == 200
        yer_funded = r_close_adm2.json()["balances_by_currency"]["YER"]
        assert yer_funded["refunds_out"] == 1500.0
        assert yer_funded["main_box_funding"] == 1500.0
        assert yer_funded["expected_cash"] == 0.0
        assert yer_funded["difference"] == 0.0

        # بعد الإغلاق يمكن فتح وردية جديدة للمدير
        sh_adm3 = await client.post("/api/finance/shifts/open", json={"starting_balance": 0}, headers=adm_hdr)
        assert sh_adm3.status_code == 201

        # ── 6) نقطة ملخص الوردية GET /api/finance/shifts/{shift_id}/summary ──
        # موظف2 (غير المالك) يطلب ملخص وردية موظف1 -> 403
        await _login(client, "emp2_7c1", "Emp2Pass!7c1")
        r_sum_forbid = await client.get(f"/api/finance/shifts/{sh_emp1_id}/summary")
        assert r_sum_forbid.status_code == 403

        # المالك (emp1) ينجح
        emp1_hdr = await _login(client, "emp1_7c1", "Emp1Pass!7c1")
        r_sum_owner = await client.get(f"/api/finance/shifts/{sh_emp1_id}/summary")
        assert r_sum_owner.status_code == 200
        assert r_sum_owner.json()["shift"]["id"] == sh_emp1_id

        # المحاسب والمدير ينجحان حتى لوردية مغلقة (sh_adm2_id)
        for uname, upass in [("acc_7c1", "AccPass!7c1"), ("adm_7c1", "AdmPass!7c1")]:
            await _login(client, uname, upass)
            r_sum_closed = await client.get(f"/api/finance/shifts/{sh_adm2_id}/summary")
            assert r_sum_closed.status_code == 200
            data_sum = r_sum_closed.json()
            assert data_sum["shift"]["status"] == "closed"
            assert data_sum["counts_by_type"]["refund"] == 1
            assert data_sum["balances_by_currency"]["YER"]["main_box_funding"] == 1500.0
            assert len(data_sum["transactions"]) == 1
            assert data_sum["transactions"][0]["type"] == "refund"

        # غير مسجل (مسح الكوكيز) -> 401
        client.cookies.clear()
        r_sum_unauth = await client.get(f"/api/finance/shifts/{sh_adm2_id}/summary")
        assert r_sum_unauth.status_code == 401

        # ── 7) الوردية القديمة stale = true دون منع العمل ──
        async with Session() as s:
            sh_row = (await s.execute(select(CashShift).where(CashShift.id == sh_emp1_id))).scalar_one()
            sh_row.opened_at = datetime.now(timezone.utc) - timedelta(days=2)
            await s.commit()

        emp1_hdr = await _login(client, "emp1_7c1", "Emp1Pass!7c1")
        r_stale = await client.get("/api/finance/shifts/active")
        assert r_stale.status_code == 200
        assert r_stale.json()["shift"]["stale"] is True
        assert r_stale.json()["shift"]["opened_hours"] >= 47.0

        # العمل لا يُمنع رغم stale = true
        r_work_stale = await client.post(
            "/api/finance/receipt-voucher",
            json={
                "entity_type": "customer",
                "entity_id": cust_id,
                "amount": 50,
                "currency": "YER",
                "payment_method": "cash",
                "transaction_date": today_str,
            },
            headers=emp1_hdr,
        )
        assert r_work_stale.status_code == 201, r_work_stale.text


def test_stage_7c1_mandatory_unique_shift_and_funding():
    asyncio.run(_run_7c1_tests())
