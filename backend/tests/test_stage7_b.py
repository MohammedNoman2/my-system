"""
Stage 7-B Verification Suite (210mm x 73mm Thermal Batch Printing):
1. HTML page size & margins for thermal (210mm 73mm, margin: 0) and A4 landscape.
2. All 5 booking types render via WeasyPrint to exactly 1 page (210 +/- 0.5 x 73 +/- 0.5 mm) even with long fields.
3. No silent clipping: extracted text via pypdf contains ticket number, long passenger/customer name, and long notes.
4. Batch print-batch PDF for N in (1, 2, 5) produces exactly N pages in exact requested order.
5. Zero waste: no break-after/page-break-after in batch HTML, only .ticket + .ticket break-before separator.
6. Permissions & validation: employee 403 on other's booking, admin/accountant 200, missing 404, >50 -> 400, empty/invalid -> 400, dedupe preserves order, unauth -> 401.
7. Route ordering regression: GET /api/bookings/print-batch?ids=1 is not captured by /{id}.
8. HTML escaping in batch output (<script>alert(1)</script> -> &lt;script&gt;alert(1)&lt;/script&gt;).
9. Regression on GET /api/bookings/{id}/print (thermal/a4, html/pdf).
"""
import asyncio
import io
import sys
from contextlib import asynccontextmanager
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload
from weasyprint import HTML

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import office_today
from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.middleware.rate_limit import limiter
from app.models.booking import Booking
from app.models.customer import Customer
from app.models.exchange_rate import ExchangeRate
from app.models.settings import Settings as OfficeSettings
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.accounting_service import init_chart_of_accounts
from app.services.counter_service import init_reference_counters
from app.services.print_service import generate_voucher_html
from main import app


def _reset_limiter() -> None:
    try:
        limiter.reset()
    except Exception:
        try:
            limiter._storage.reset()
        except Exception:
            pass


def _norm_pdf_text(text: str) -> str:
    """يطبع النص المستخرج من PDF عبر تطبيع الفراغات لدعم مقارنة الكلمات والرموز بدقة."""
    return " ".join((text or "").split())


def _assert_contains_words(extracted: str, expected: str) -> None:
    """يتحقق من ظهور جميع مقاطع النص المتوقع في PDF (مع مراعاة احتمال التفاف الأسطر أو ترتيب BiDi في pypdf)."""
    norm_ext = _norm_pdf_text(extracted)
    for token in (expected or "").split():
        if token in norm_ext or token[::-1] in norm_ext:
            continue
        raise AssertionError(f"Expected token '{token}' (from '{expected}') missing in extracted PDF text: {norm_ext}")


def _assert_page_size_210x73_mm(pdf_page, weasy_page=None) -> None:
    w_mm = float(pdf_page.mediabox.width) * 25.4 / 72.0
    h_mm = float(pdf_page.mediabox.height) * 25.4 / 72.0
    assert abs(w_mm - 210.0) <= 0.5, f"Expected width 210mm, got {w_mm:.2f}mm"
    assert abs(h_mm - 73.0) <= 0.5, f"Expected height 73mm, got {h_mm:.2f}mm"
    if weasy_page is not None:
        wp_w = float(weasy_page.width) * 25.4 / 96.0
        wp_h = float(weasy_page.height) * 25.4 / 96.0
        assert abs(wp_w - 210.0) <= 0.5, f"Expected WeasyPrint width 210mm, got {wp_w:.2f}mm"
        assert abs(wp_h - 73.0) <= 0.5, f"Expected WeasyPrint height 73mm, got {wp_h:.2f}mm"


@asynccontextmanager
async def _isolated_env():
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
                    username="admin_7b",
                    password_hash=get_password_hash("AdminPass!7b"),
                    full_name="مدير 7B",
                    role=UserRole.ADMIN,
                    is_active=True,
                ),
                User(
                    username="emp1_7b",
                    password_hash=get_password_hash("Emp1Pass!7b"),
                    full_name="موظف اول 7B",
                    role=UserRole.EMPLOYEE,
                    is_active=True,
                ),
                User(
                    username="emp2_7b",
                    password_hash=get_password_hash("Emp2Pass!7b"),
                    full_name="موظف ثاني 7B",
                    role=UserRole.EMPLOYEE,
                    is_active=True,
                ),
                User(
                    username="acc_7b",
                    password_hash=get_password_hash("AccPass!7b"),
                    full_name="محاسب 7B",
                    role=UserRole.ACCOUNTANT,
                    is_active=True,
                ),
                OfficeSettings(
                    office_name="عالم النقل للسفريات",
                    tagline="للسفريات والنقل البري والتخليص",
                    address="صنعاء - الستين الجنوبي - جوار أبراج النيل",
                    phone_numbers="778699440 - 771609217",
                    footer_text="عالم النقل للسفريات - ثقتكم رصيدنا الأعلى",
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


async def _login(client: AsyncClient, username: str, password: str) -> dict:
    _reset_limiter()
    res = await client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"X-CSRF-Token": res.json()["csrf_token"]}


async def _create_five_long_bookings(client: AsyncClient, Session, headers: dict):
    today = office_today()
    async with Session() as s:
        supp = Supplier(name="شركة خطوط النقل الدولية المتحدة", phone_number="770500001", balance=Decimal("0"))
        s.add(supp)
        await s.commit()
        await s.refresh(supp)
        supp_id = supp.id

    long_notes = "ملاحظة طويلة جدا للتحقق من عدم قص أي حقل داخل التذكرة الحرارية الجديدة"
    created = []

    # 1. Flight (with 3-part name + long last name ~40 chars)
    cust_f = Customer(name="عبدالرحمن عبدالله محمد الصالحي", phone_number="770511001", balance=Decimal("0"))
    # 2. Transport
    cust_t = Customer(name="خالد منصور علي الهمداني اليماني", phone_number="770511002", balance=Decimal("0"))
    # 3. Visa
    cust_v = Customer(name="فاطمة يحيى حسين الشامي المقطري", phone_number="770511003", balance=Decimal("0"))
    # 4. Passport
    cust_p = Customer(name="ابراهيم صالح ناصر الشرعبي الحالمي", phone_number="770511004", balance=Decimal("0"))
    # 5. Parcel
    cust_pr = Customer(name="شركة الأمانة التجارية للشحن السريع", phone_number="770511005", balance=Decimal("0"))
    async with Session() as s:
        s.add_all([cust_f, cust_t, cust_v, cust_p, cust_pr])
        await s.commit()
        for c in (cust_f, cust_t, cust_v, cust_p, cust_pr):
            await s.refresh(c)

    payloads = [
        (
            "flight",
            {
                "type": "flight",
                "customer_id": cust_f.id,
                "supplier_id": supp_id,
                "cost_price": 400,
                "selling_price": 480,
                "paid_amount": 0,
                "currency": "USD",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": long_notes,
                "flight_details": {
                    "first_middle_name": "عبدالرحمن عبدالله محمد",
                    "last_name": "الصالحي الهمداني",
                    "passenger_category": "adult",
                    "airline_company": "الخطوط الجوية اليمنية",
                    "flight_number": "IY604",
                    "departure_airport": "مطار صنعاء الدولي",
                    "arrival_airport": "مطار القاهرة الدولي",
                    "departure_date": (today + timedelta(days=2)).isoformat(),
                    "departure_time": "10:30:00",
                    "passenger_phone": "770511001",
                    "passport_number": "P88997766",
                    "birth_date": "1988-03-15",
                    "birth_place": "صنعاء",
                },
            },
            "عبدالرحمن عبدالله محمد الصالحي الهمداني",
        ),
        (
            "transport",
            {
                "type": "transport",
                "customer_id": cust_t.id,
                "supplier_id": supp_id,
                "cost_price": 20000,
                "selling_price": 28000,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": long_notes,
                "transport_details": {
                    "first_middle_name": "خالد منصور علي",
                    "last_name": "الهمداني اليماني",
                    "transport_company": "شركة البركة للنقل الدولي",
                    "departure_station": "صنعاء - الستين",
                    "arrival_station": "الرياض - البطحاء",
                    "travel_date": (today + timedelta(days=2)).isoformat(),
                    "travel_time": "08:00:00",
                    "passenger_phone": "770511002",
                    "id_type": "national_id",
                    "id_number": "01020304055",
                    "birth_date": "1991-07-10",
                    "birth_place": "تعز",
                },
            },
            "خالد منصور علي الهمداني اليماني",
        ),
        (
            "visa",
            {
                "type": "visa",
                "customer_id": cust_v.id,
                "supplier_id": supp_id,
                "cost_price": 300,
                "selling_price": 450,
                "paid_amount": 0,
                "currency": "SAR",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": long_notes,
                "visa_details": {
                    "first_middle_name": "فاطمة يحيى حسين",
                    "last_name": "الشامي المقطري",
                    "visa_type": "زيارة عائلية متعددة",
                    "application_date": today.isoformat(),
                    "applicant_phone": "770511003",
                    "passport_number": "A77665544",
                    "birth_date": "1994-11-20",
                    "birth_place": "إب",
                },
            },
            "فاطمة يحيى حسين الشامي المقطري",
        ),
        (
            "passport",
            {
                "type": "passport",
                "customer_id": cust_p.id,
                "supplier_id": supp_id,
                "cost_price": 18000,
                "selling_price": 25000,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": long_notes,
                "passport_details": {
                    "first_middle_name": "ابراهيم صالح ناصر",
                    "last_name": "الشرعبي الحالمي",
                    "passport_type": "renewal",
                    "priority": "urgent",
                    "issuing_office": "مصلحة الجوازات - صنعاء",
                    "application_date": today.isoformat(),
                    "expected_delivery_date": (today + timedelta(days=3)).isoformat(),
                    "applicant_phone": "770511004",
                    "id_number": "02030405066",
                    "birth_date": "1986-01-05",
                    "birth_place": "عدن",
                },
            },
            "ابراهيم صالح ناصر الشرعبي الحالمي",
        ),
        (
            "parcel",
            {
                "type": "parcel",
                "customer_id": cust_pr.id,
                "supplier_id": supp_id,
                "cost_price": 70,
                "selling_price": 120,
                "paid_amount": 0,
                "currency": "SAR",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": long_notes,
                "parcel_details": {
                    "sender_name": "شركة الأمانة التجارية للشحن السريع",
                    "sender_phone": "770511005",
                    "receiver_name": "مؤسسة الوفاء للتجارة العامة",
                    "receiver_phone": "770511009",
                    "delivery_destination": "جدة - حي البلد",
                    "parcel_type": "طرود تجارية ومستندات رسمية",
                    "weight": 4.5,
                    "content_description": "وثائق وعينات تجارية مغلفة",
                    "shipping_date": today.isoformat(),
                },
            },
            "شركة الأمانة التجارية للشحن السريع",
        ),
    ]

    for btype, payload, key_name in payloads:
        res = await client.post("/api/bookings/", json=payload, headers=headers)
        assert res.status_code == 201, f"{btype}: {res.text}"
        data = res.json()
        created.append((btype, data["id"], data["ticket_number"], key_name, long_notes))

    return created


async def _run_7b_tests():
    async with _isolated_env() as (client, Session):
        emp1_headers = await _login(client, "emp1_7b", "Emp1Pass!7b")
        five = await _create_five_long_bookings(client, Session, emp1_headers)

        # 1. HTML size check (thermal 210mm 73mm margin: 0, no 80mm 60mm, a4 untouched)
        first_id = five[0][1]
        r_th = await client.get(f"/api/bookings/{first_id}/print?mode=thermal&format=html")
        assert r_th.status_code == 200
        assert "size: 210mm 73mm;" in r_th.text
        assert "margin: 0;" in r_th.text
        assert "80mm 60mm" not in r_th.text

        r_a4 = await client.get(f"/api/bookings/{first_id}/print?mode=a4&format=html")
        assert r_a4.status_code == 200
        assert "size: A4 landscape;" in r_a4.text

        # 2 & 3. Single page 210x73mm & no silent clipping via WeasyPrint + pypdf for all 5 types
        async with Session() as s:
            office_s = (await s.execute(select(OfficeSettings).limit(1))).scalar_one()
            for btype, bid, tnum, key_name, long_notes in five:
                bk = (
                    await s.execute(
                        select(Booking)
                        .where(Booking.id == bid)
                        .options(
                            selectinload(Booking.customer),
                            selectinload(Booking.employee),
                            selectinload(Booking.supplier),
                            selectinload(Booking.flight_details),
                            selectinload(Booking.transport_details),
                            selectinload(Booking.visa_details),
                            selectinload(Booking.passport_details),
                            selectinload(Booking.parcel_details),
                        )
                    )
                ).scalar_one()
                html = generate_voucher_html(bk, office_s, mode="thermal")
                doc = HTML(string=html).render()
                assert len(doc.pages) == 1, f"{btype} produced {len(doc.pages)} pages instead of 1"
                pdf_bytes = doc.write_pdf()
                reader = PdfReader(io.BytesIO(pdf_bytes))
                assert len(reader.pages) == 1, f"{btype} PDF has {len(reader.pages)} pages"
                _assert_page_size_210x73_mm(reader.pages[0], doc.pages[0])
                extracted = reader.pages[0].extract_text() or ""
                _assert_contains_words(extracted, tnum)
                _assert_contains_words(extracted, key_name)
                _assert_contains_words(extracted, long_notes)

        # 4. Batch PDF sizes 1, 2, 5 -> exactly N pages with matching ticket numbers in exact order
        for batch_n in (1, 2, 5):
            subset = five[:batch_n]
            ids_str = ",".join(str(item[1]) for item in subset)
            pdf_res = await client.get(f"/api/bookings/print-batch?ids={ids_str}&mode=thermal&format=pdf")
            assert pdf_res.status_code == 200, pdf_res.text
            assert "application/pdf" in pdf_res.headers.get("content-type", "")
            reader = PdfReader(io.BytesIO(pdf_res.content))
            assert len(reader.pages) == batch_n, f"Batch N={batch_n} returned {len(reader.pages)} pages"
            for idx, item in enumerate(subset):
                _assert_page_size_210x73_mm(reader.pages[idx])
                page_txt = reader.pages[idx].extract_text() or ""
                _assert_contains_words(page_txt, item[2])

        # 5. Waste prevention (no break-after, only .ticket + .ticket break-before, count sections)
        all_ids = ",".join(str(item[1]) for item in five)
        batch_html_res = await client.get(f"/api/bookings/print-batch?ids={all_ids}&mode=thermal&format=html")
        assert batch_html_res.status_code == 200
        bhtml = batch_html_res.text
        assert "break-after" not in bhtml
        assert "page-break-after" not in bhtml
        assert ".ticket + .ticket" in bhtml
        assert "break-before: page;" in bhtml
        assert bhtml.count('<section class="ticket">') == 5

        single_html_res = await client.get(f"/api/bookings/print-batch?ids={five[0][1]}&mode=thermal&format=html")
        assert single_html_res.status_code == 200
        assert single_html_res.text.count('<section class="ticket">') == 1
        assert "break-after" not in single_html_res.text

        # 6. Permissions, dedupe, validation, 404, >50, empty, unauth
        # Dedupe preserves first-occurrence order (id2, id1, id2 -> 2 pages: id2 then id1)
        dedupe_res = await client.get(
            f"/api/bookings/print-batch?ids={five[1][1]},{five[0][1]},{five[1][1]}&mode=thermal&format=pdf"
        )
        assert dedupe_res.status_code == 200
        dedupe_reader = PdfReader(io.BytesIO(dedupe_res.content))
        assert len(dedupe_reader.pages) == 2
        _assert_contains_words(dedupe_reader.pages[0].extract_text() or "", five[1][2])
        _assert_contains_words(dedupe_reader.pages[1].extract_text() or "", five[0][2])

        # Validation errors -> 400 / 404
        assert (await client.get("/api/bookings/print-batch?ids=")).status_code == 400
        assert (await client.get("/api/bookings/print-batch?ids=abc")).status_code == 400
        too_many = ",".join(str(i) for i in range(1, 52))
        assert (await client.get(f"/api/bookings/print-batch?ids={too_many}")).status_code == 400
        assert (await client.get(f"/api/bookings/print-batch?ids={five[0][1]},999999")).status_code == 404

        # Route ordering regression: GET /api/bookings/print-batch?ids=1 returns 200 (not 422 from /{id})
        route_order = await client.get(f"/api/bookings/print-batch?ids={five[0][1]}")
        assert route_order.status_code == 200

        # Employee 2 cannot print Employee 1's booking -> 403
        await _login(client, "emp2_7b", "Emp2Pass!7b")
        assert (await client.get(f"/api/bookings/print-batch?ids={all_ids}")).status_code == 403

        # Accountant & Admin succeed -> 200
        await _login(client, "acc_7b", "AccPass!7b")
        assert (await client.get(f"/api/bookings/print-batch?ids={all_ids}")).status_code == 200
        adm_headers = await _login(client, "admin_7b", "AdminPass!7b")
        assert (await client.get(f"/api/bookings/print-batch?ids={all_ids}")).status_code == 200

        # 8. HTML escaping in batch output
        xss = "<script>alert(1)</script>"
        async with Session() as s:
            xss_cust = Customer(name=xss, phone_number="770599001", balance=Decimal("0"))
            supp2 = (await s.execute(select(Supplier).limit(1))).scalar_one()
            s.add(xss_cust)
            await s.commit()
            await s.refresh(xss_cust)
            xss_cust_id, supp2_id = xss_cust.id, supp2.id

        xss_res = await client.post(
            "/api/bookings/",
            json={
                "type": "parcel",
                "customer_id": xss_cust_id,
                "supplier_id": supp2_id,
                "cost_price": 50,
                "selling_price": 100,
                "paid_amount": 0,
                "currency": "YER",
                "payment_method": "cash",
                "use_credit_balance": False,
                "notes": xss,
                "parcel_details": {
                    "sender_name": xss,
                    "sender_phone": "770599001",
                    "receiver_name": "مستلم",
                    "receiver_phone": "770599002",
                    "delivery_destination": "صنعاء",
                    "parcel_type": "وثيقة",
                    "weight": 1.0,
                    "shipping_date": office_today().isoformat(),
                },
            },
            headers=adm_headers,
        )
        assert xss_res.status_code == 201, xss_res.text
        xss_bid = xss_res.json()["id"]
        xss_batch = await client.get(f"/api/bookings/print-batch?ids={xss_bid}&mode=thermal&format=html")
        assert xss_batch.status_code == 200
        assert xss not in xss_batch.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in xss_batch.text

        # 9. Regression on GET /{id}/print (thermal & a4, html & pdf)
        for m in ("thermal", "a4"):
            for fmt in ("html", "pdf"):
                reg = await client.get(f"/api/bookings/{first_id}/print?mode={m}&format={fmt}")
                assert reg.status_code == 200, f"GET /{first_id}/print?mode={m}&format={fmt} failed: {reg.text}"
                if fmt == "pdf":
                    assert "application/pdf" in reg.headers.get("content-type", "")

        # Unauthenticated -> 401
        client.cookies.clear()
        unauth = await client.get(f"/api/bookings/print-batch?ids={first_id}")
        assert unauth.status_code == 401


def test_stage_7b_thermal_210x73_and_batch_print():
    asyncio.run(_run_7b_tests())
