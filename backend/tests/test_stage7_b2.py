"""
اختبارات المرحلة 7-B2:
1. مقاسات التذاكر الحرارية (210×73 مم) للأنواع الخمسة ببيانات طويلة واقعية.
2. أحجام الخطوط الفعلية عبر pypdf (visitor_text) في الوضع الحراري ووضع A4.
3. امتلاء المساحة الرأسية في التذكرة الحرارية (أعلى نقطة نص ضمن 8 مم، وأدنى نقطة ضمن 10 مم).
4. سند القبض/الدفع الحراري: 0 تخصيصات (صفحة واحدة)، تخصيص واحد (صفحة واحدة)، 8 تخصيصات (عدة صفحات 210×73 مم دون صفحة تذييل منفردة).
"""
import io
import math
import sys
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from pypdf import PdfReader
from weasyprint import HTML

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models.booking import BookingStatus, BookingType
from app.models.settings import Settings
from app.services.print_service import (
    generate_financial_voucher_html,
    generate_voucher_pdf,
)

PT_PER_MM = 72.0 / 25.4


def _mm(pt: float) -> float:
    return float(pt) / PT_PER_MM


def _make_settings() -> Settings:
    return Settings(
        office_name="عالم النقل للسفريات",
        tagline="للسفريات والنقل البري والتخليص",
        address="صنعاء - الستين الجنوبي - جوار أبراج النيل",
        phone_numbers="771609217 - 778699440",
        footer_text="عالم النقل للسفريات - ثقتكم رصيدنا الأعلى",
        default_currency="YER",
    )


def _make_long_booking(btype: BookingType):
    emp = SimpleNamespace(full_name="محمد أحمد الصالحي")
    common = dict(
        id=900,
        type=btype,
        status=BookingStatus.CONFIRMED,
        booking_date=datetime(2026, 12, 7, 14, 30),
        employee=emp,
        notes="ملاحظة طويلة للتحقق البصري من عدم قص أي حقل أو تداخل الأسطر داخل مقاس 210×73 مم",
    )
    if btype == BookingType.FLIGHT:
        return SimpleNamespace(
            **common,
            ticket_number="FL-7201",
            currency="USD",
            selling_price=Decimal("480.00"),
            paid_amount=Decimal("480.00"),
            remaining_amount=Decimal("0.00"),
            flight_details=SimpleNamespace(
                passport_number="P88997766",
                passenger_phone="770511001",
                passenger_name="عبدالرحمن عبدالله محمد الصالحي الهمداني",
                departure_date=date(2026, 12, 10),
                departure_time=time(10, 30),
                arrival_airport="مطار القاهرة الدولي",
                departure_airport="مطار صنعاء الدولي",
                airline_company="الخطوط الجوية اليمنية",
                flight_number="IY604",
                ticket_type="roundtrip",
            ),
        )
    if btype == BookingType.TRANSPORT:
        return SimpleNamespace(
            **common,
            ticket_number="TR-7202",
            currency="YER",
            selling_price=Decimal("28000.00"),
            paid_amount=Decimal("10000.00"),
            remaining_amount=Decimal("18000.00"),
            transport_details=SimpleNamespace(
                travel_date=date(2026, 12, 10),
                travel_time=time(8, 0),
                passenger_phone="770511002",
                passenger_name="خالد منصور علي الهمداني اليماني",
                arrival_station="الرياض - البطحاء",
                departure_station="صنعاء - الستين",
                id_number="01020304055",
                transport_company="شركة البركة للنقل الدولي",
            ),
        )
    if btype == BookingType.VISA:
        return SimpleNamespace(
            **common,
            ticket_number="VI-7203",
            currency="SAR",
            selling_price=Decimal("450.00"),
            paid_amount=Decimal("0.00"),
            remaining_amount=Decimal("450.00"),
            visa_details=SimpleNamespace(
                application_date=date(2026, 12, 7),
                applicant_phone="770511003",
                applicant_name="فاطمة يحيى حسين الشامي المقطري",
                birth_place="إب",
                visa_type="زيارة عائلية متعددة",
                passport_number="A77665544",
                birth_date=date(1994, 11, 20),
            ),
        )
    if btype == BookingType.PASSPORT:
        return SimpleNamespace(
            **common,
            ticket_number="PA-7204",
            currency="YER",
            selling_price=Decimal("25000.00"),
            paid_amount=Decimal("25000.00"),
            remaining_amount=Decimal("0.00"),
            passport_details=SimpleNamespace(
                applicant_phone="770511004",
                applicant_name="ابراهيم صالح ناصر الشرعبي الحالمي",
                priority="urgent",
                id_number="02030405066",
                passport_type=SimpleNamespace(value="renewal"),
                birth_date=date(1986, 1, 5),
                expected_delivery_date=date(2026, 12, 12),
            ),
        )
    return SimpleNamespace(
        **common,
        ticket_number="PR-7205",
        currency="SAR",
        selling_price=Decimal("120.00"),
        paid_amount=Decimal("120.00"),
        remaining_amount=Decimal("0.00"),
        parcel_details=SimpleNamespace(
            shipping_date=date(2026, 12, 7),
            sender_phone="770511005",
            sender_name="شركة الأمانة التجارية للشحن السريع",
            delivery_destination="جدة - حي البلد",
            receiver_phone="770511009",
            receiver_name="مؤسسة الوفاء للتجارة العامة",
            parcel_type="طرود تجارية ومستندات رسمية",
            content_description="وثائق وعينات تجارية مغلفة",
            weight=Decimal("4.50"),
        ),
    )


def _extract_spans(page):
    spans = []

    def visitor(text, cm, tm, font_dict, font_size):
        if not text or not text.strip():
            return
        tm_scale = math.hypot(tm[2], tm[3]) or 1.0
        cm_scale = math.hypot(cm[2], cm[3]) or 1.0
        eff_pt = float(font_size) * tm_scale * cm_scale
        # موضع y الفعلي بتطبيق مصفوفة cm على نقطة النص (tm[4], tm[5])
        x_pt = cm[0] * tm[4] + cm[2] * tm[5] + cm[4]
        y_pt = cm[1] * tm[4] + cm[3] * tm[5] + cm[5]
        spans.append(
            {
                "text": text.strip(),
                "size_pt": eff_pt,
                "x_pt": x_pt,
                "y_pt": y_pt,
            }
        )

    page.extract_text(visitor_text=visitor)
    return spans


def test_stage7_b2_thermal_tickets_sizes_and_fill():
    settings = _make_settings()
    for btype in (
        BookingType.FLIGHT,
        BookingType.TRANSPORT,
        BookingType.VISA,
        BookingType.PASSPORT,
        BookingType.PARCEL,
    ):
        booking = _make_long_booking(btype)
        pdf_bytes = generate_voucher_pdf(booking, settings, mode="thermal")
        reader = PdfReader(io.BytesIO(pdf_bytes))
        assert len(reader.pages) == 1, f"{btype.value}: متوقع صفحة واحدة، وُجد {len(reader.pages)}"

        page = reader.pages[0]
        w_mm = _mm(page.mediabox.width)
        h_mm = _mm(page.mediabox.height)
        assert 209.5 <= w_mm <= 210.5, f"{btype.value}: العرض {w_mm:.2f}mm"
        assert 72.5 <= h_mm <= 73.5, f"{btype.value}: الارتفاع {h_mm:.2f}mm"

        spans = _extract_spans(page)
        assert spans, f"{btype.value}: لم يُستخرج أي نص"

        sizes = [s["size_pt"] for s in spans]
        min_any = min(sizes)
        max_any = max(sizes)
        assert min_any >= 6.0, f"{btype.value}: أصغر خط {min_any:.2f}pt < 6.0pt"
        assert max_any >= 13.0, f"{btype.value}: أكبر خط {max_any:.2f}pt < 13.0pt"

        # فحص نص قيم الجدول (نبحث عن رقم الهاتف والسعر الإجمالي واسم العميل/المرسل)
        full_text = page.extract_text() or ""
        assert booking.ticket_number in full_text
        price_token = f"{booking.selling_price:,.2f}"
        price_spans = [s for s in spans if price_token in s["text"] or booking.currency in s["text"]]
        assert price_spans, f"{btype.value}: لم يُعثر على نص السعر في الجدول"
        assert min(s["size_pt"] for s in price_spans) >= 8.5, (
            f"{btype.value}: خط قيمة الجدول أصغر من 8.5pt: {[s['size_pt'] for s in price_spans]}"
        )

        # امتلاء المساحة الرأسية: أدنى نقطة نص ضمن 10mm من الأسفل وأعلى نقطة ضمن 8mm من الأعلى
        y_min_mm = _mm(min(s["y_pt"] for s in spans))
        y_max_mm = _mm(max(s["y_pt"] for s in spans))
        top_gap_mm = h_mm - y_max_mm
        assert y_min_mm <= 10.0, f"{btype.value}: فراغ سفلي كبير {y_min_mm:.2f}mm > 10mm"
        assert top_gap_mm <= 8.0, f"{btype.value}: فراغ علوي كبير {top_gap_mm:.2f}mm > 8mm"


def test_stage7_b2_a4_ticket_sizes():
    settings = _make_settings()
    booking = _make_long_booking(BookingType.FLIGHT)
    pdf_bytes = generate_voucher_pdf(booking, settings, mode="a4")
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) == 1

    page = reader.pages[0]
    w_mm = _mm(page.mediabox.width)
    h_mm = _mm(page.mediabox.height)
    assert 296.0 <= w_mm <= 298.0
    assert 209.0 <= h_mm <= 211.0

    spans = _extract_spans(page)
    price_spans = [s for s in spans if "480.00" in s["text"]]
    assert price_spans
    assert min(s["size_pt"] for s in price_spans) >= 10.5
    assert max(s["size_pt"] for s in spans) >= 18.0


def test_stage7_b2_financial_vouchers_thermal_and_a4():
    settings = _make_settings()
    voucher_rc = SimpleNamespace(
        transaction_id="RC-8101",
        type="payment_in",
        payment_method="cash",
        currency="SAR",
        amount=Decimal("1600.00"),
        transaction_date=date(2026, 12, 7),
        reference_number="REF-12345",
        notes="سند قبض لعدة تذاكر",
        is_void=False,
    )
    voucher_py = SimpleNamespace(
        transaction_id="PY-8102",
        type="payment_out",
        payment_method="bank_transfer",
        currency="USD",
        amount=Decimal("500.00"),
        transaction_date=date(2026, 12, 7),
        reference_number="BNK-9988",
        notes="سند صرف للمورد بدون تخصيصات",
        is_void=False,
    )

    # 1) بلا تخصيصات -> صفحة واحدة 210×73
    html_0 = generate_financial_voucher_html(
        voucher_py, "شركة النقل الدولية", "770123456", settings, [], "أحمد المحاسب", mode="thermal"
    )
    r0 = PdfReader(io.BytesIO(HTML(string=html_0).write_pdf()))
    assert len(r0.pages) == 1
    assert 209.5 <= _mm(r0.pages[0].mediabox.width) <= 210.5
    assert 72.5 <= _mm(r0.pages[0].mediabox.height) <= 73.5

    # 2) تخصيص واحد -> صفحة واحدة 210×73
    alloc_1 = [
        {
            "ticket_number": "FL-9001",
            "allocated_amount": 1600.0,
            "exchange_rate": "1.0000",
            "allocated_in_booking_currency": 1600.0,
            "target_currency": "SAR",
        }
    ]
    html_1 = generate_financial_voucher_html(
        voucher_rc, "شركة السلام للسياحة", "770998877", settings, alloc_1, "أحمد المحاسب", mode="thermal"
    )
    r1 = PdfReader(io.BytesIO(HTML(string=html_1).write_pdf()))
    assert len(r1.pages) == 1
    assert 209.5 <= _mm(r1.pages[0].mediabox.width) <= 210.5
    assert 72.5 <= _mm(r1.pages[0].mediabox.height) <= 73.5

    # 3) ثمانية تخصيصات -> أكثر من صفحة، كلها 210×73، التذاكر الـ 8 موجودة، والصفحة الأخيرة تحوي صفوفاً وليس التذييل وحده
    alloc_8 = [
        {
            "ticket_number": f"FL-900{i}",
            "allocated_amount": 200.0,
            "exchange_rate": "1.0000",
            "allocated_in_booking_currency": 200.0,
            "target_currency": "SAR",
        }
        for i in range(1, 9)
    ]
    html_8 = generate_financial_voucher_html(
        voucher_rc, "شركة السلام للسياحة", "770998877", settings, alloc_8, "أحمد المحاسب", mode="thermal"
    )
    r8 = PdfReader(io.BytesIO(HTML(string=html_8).write_pdf()))
    assert len(r8.pages) > 1
    all_text_pages = [(p.extract_text() or "") for p in r8.pages]
    for p in r8.pages:
        assert 209.5 <= _mm(p.mediabox.width) <= 210.5
        assert 72.5 <= _mm(p.mediabox.height) <= 73.5
    joined = "\n".join(all_text_pages)
    for i in range(1, 9):
        assert f"FL-900{i}" in joined

    last_page_text = all_text_pages[-1]
    assert settings.footer_text in last_page_text
    assert any(f"FL-900{i}" in last_page_text for i in range(1, 9)), (
        f"الصفحة الأخيرة تحتوي التذييل وحده بلا صفوف تخصيص:\n{last_page_text}"
    )

    # 4) وضع A4 للسند المالي
    html_a4 = generate_financial_voucher_html(
        voucher_rc, "شركة السلام للسياحة", "770998877", settings, alloc_1, "أحمد المحاسب", mode="a4"
    )
    r_a4 = PdfReader(io.BytesIO(HTML(string=html_a4).write_pdf()))
    assert len(r_a4.pages) == 1
    assert 296.0 <= _mm(r_a4.pages[0].mediabox.width) <= 298.0
    assert 209.0 <= _mm(r_a4.pages[0].mediabox.height) <= 211.0
