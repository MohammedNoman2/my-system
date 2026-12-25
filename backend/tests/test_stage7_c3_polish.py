"""
Stage 7-C3-Polish Verification Suite (SQLite in-memory + real HTTP ASGI):
1. GET /static/fonts/Cairo-Regular.ttf and Cairo-Bold.ttf -> 200 OK.
2. HTML preview routes (single booking, batch bookings, financial voucher) emit /static/fonts/Cairo- and NO file:///.
3. Default print_service functions (for_browser=False) keep file:/// for WeasyPrint PDF compatibility.
4. GET /api/finance/transactions/summary returns true DB-wide totals per type and currency excluding is_void=True.
"""
import asyncio
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.middleware.rate_limit import limiter
from app.models.accounting import AccountCurrency
from app.models.customer import Customer
from app.models.financial import EntityType, FinancialTransaction, PaymentMethod, TransactionType
from app.models.settings import Settings
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.counter_service import init_reference_counters
from app.services.print_service import _font_face_css
from main import app


async def _run_stage7_c3_polish_checks():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_factory() as db:
        await init_reference_counters(db)
        admin = User(
            username="admin_p",
            password_hash=get_password_hash("AdminPass#12345"),
            full_name="المدير",
            role=UserRole.ADMIN,
            is_active=True,
        )
        cust = Customer(name="عميل اختبار التنظيف", phone_number="771111111", id_number="ID-POLISH-1")
        supp = Supplier(name="مورد اختبار التنظيف", phone_number="772222222")
        office = Settings(office_name="عالم النقل", tagline="اختبار", default_currency="YER")
        db.add_all([admin, cust, supp, office])
        await db.flush()
        admin_id, cust_id, supp_id = admin.id, cust.id, supp.id
        await db.commit()

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    limiter.enabled = False
    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Static font files served with 200 OK
            r_reg = await client.get("/static/fonts/Cairo-Regular.ttf")
            r_bold = await client.get("/static/fonts/Cairo-Bold.ttf")
            assert r_reg.status_code == 200 and len(r_reg.content) > 1000
            assert r_bold.status_code == 200 and len(r_bold.content) > 1000

            # 2. _font_face_css keeps file:/// when for_browser=False and uses /static/fonts when True
            pdf_css = _font_face_css(for_browser=False)
            web_css = _font_face_css(for_browser=True)
            assert "file:///" in pdf_css
            assert "/static/fonts/Cairo-Regular.ttf" in web_css
            assert "/static/fonts/Cairo-Bold.ttf" in web_css
            assert "file:///" not in web_css

            # Login as admin
            login = await client.post(
                "/api/auth/login",
                json={"username": "admin_p", "password": "AdminPass#12345"},
            )
            assert login.status_code == 200
            headers = {"X-CSRF-Token": login.json()["csrf_token"]}

            # Open shift
            sh = await client.post(
                "/api/finance/shifts/open",
                json={"opening_yer": 100000, "opening_sar": 1000, "opening_usd": 500},
                headers=headers,
            )
            assert sh.status_code == 201

            # Create a booking for print HTML checks
            today = date.today()
            bk = await client.post(
                "/api/bookings/",
                json={
                    "type": "flight",
                    "customer_id": cust_id,
                    "supplier_id": supp_id,
                    "selling_price": 200,
                    "paid_amount": 0,
                    "cost_price": 150,
                    "currency": "USD",
                    "payment_method": "cash",
                    "flight_details": {
                        "passenger_name": "مسافر اختبار الخط",
                        "passenger_phone": "771111111",
                        "passport_number": "PP-POL-1",
                        "birth_date": "1990-01-01",
                        "birth_place": "صنعاء",
                        "airline_company": "اليمنية",
                        "flight_number": "IY-900",
                        "departure_airport": "SAH",
                        "arrival_airport": "RUH",
                        "departure_date": str(today + timedelta(days=2)),
                        "departure_time": "10:00",
                        "ticket_type": "oneway",
                    },
                },
                headers=headers,
            )
            assert bk.status_code == 201, bk.text
            booking_id = bk.json()["id"]

            # 3. Single booking HTML & Batch HTML use /static/fonts/Cairo- and NO file:///
            r_single = await client.get(f"/api/bookings/{booking_id}/print?mode=thermal&format=html")
            assert r_single.status_code == 200
            assert "/static/fonts/Cairo-" in r_single.text
            assert "file:///" not in r_single.text

            r_batch = await client.get(f"/api/bookings/print-batch?ids={booking_id}&mode=a4&format=html")
            assert r_batch.status_code == 200
            assert "/static/fonts/Cairo-" in r_batch.text
            assert "file:///" not in r_batch.text

            # 4. Seed transactions (active + void) directly and verify /transactions/summary & voucher print
            async with session_factory() as db:
                tx1 = FinancialTransaction(
                    transaction_id="RC-POL-1",
                    type=TransactionType.PAYMENT_IN,
                    entity_type=EntityType.CUSTOMER,
                    entity_id=cust_id,
                    amount=Decimal("100.50"),
                    currency="USD",
                    payment_method=PaymentMethod.CASH,
                    transaction_date=today,
                    is_void=False,
                    created_by=admin_id,
                )
                tx2 = FinancialTransaction(
                    transaction_id="RC-POL-VOID",
                    type=TransactionType.PAYMENT_IN,
                    entity_type=EntityType.CUSTOMER,
                    entity_id=cust_id,
                    amount=Decimal("999.00"),
                    currency="USD",
                    payment_method=PaymentMethod.CASH,
                    transaction_date=today,
                    is_void=True,
                    void_reason="ملغي للاختبار",
                    created_by=admin_id,
                )
                tx3 = FinancialTransaction(
                    transaction_id="PY-POL-1",
                    type=TransactionType.PAYMENT_OUT,
                    entity_type=EntityType.SUPPLIER,
                    entity_id=supp_id,
                    amount=Decimal("250.00"),
                    currency="SAR",
                    payment_method=PaymentMethod.CASH,
                    transaction_date=today,
                    is_void=False,
                    created_by=admin_id,
                )
                tx4 = FinancialTransaction(
                    transaction_id="EX-POL-1",
                    type=TransactionType.EXPENSE,
                    entity_type=EntityType.NONE,
                    entity_id=None,
                    amount=Decimal("15000.00"),
                    currency="YER",
                    payment_method=PaymentMethod.CASH,
                    transaction_date=today,
                    is_void=False,
                    created_by=admin_id,
                )
                db.add_all([tx1, tx2, tx3, tx4])
                await db.flush()
                tx1_id = tx1.id
                await db.commit()

            r_voucher = await client.get(f"/api/finance/voucher/{tx1_id}/print?mode=thermal")
            assert r_voucher.status_code == 200
            assert "/static/fonts/Cairo-" in r_voucher.text
            assert "file:///" not in r_voucher.text

            r_sum = await client.get("/api/finance/transactions/summary")
            assert r_sum.status_code == 200, r_sum.text
            data = r_sum.json()
            assert data["payment_in"]["USD"] == 100.5
            assert data["payment_out"]["SAR"] == 250.0
            assert data["expense"]["YER"] == 15000.0
            assert data["payment_in"]["YER"] == 0.0
            assert data["payment_out"]["USD"] == 0.0
    finally:
        app.dependency_overrides.clear()
        limiter.enabled = True
        await engine.dispose()


def test_stage7_c3_polish():
    asyncio.run(_run_stage7_c3_polish_checks())
