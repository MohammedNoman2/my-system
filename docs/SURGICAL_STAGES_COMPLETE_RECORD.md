# السجل التوثيقي الشامل لمراحل الجراحة والتعديلات الهندسية (Step 0 → Stage 6-C)

- **المشروع:** نظام **ARP — Advanced Reservation Platform (عالم النقل)**
- **النطاق الزمني المغطى:** من المرحلة التمهيدية (`Step 0`) حتى إتمام المرحلة `Stage 6-C` (الإيداع `e10c652`)
- **تاريخ التوثيق الموحّد:** `2026-12-01`
- **المرجع الأساسي:** [ARP_COMPLETE_SYSTEM_MANUAL.md](file:///c:/Users/Mohammed/Desktop/my-system/ARP_COMPLETE_SYSTEM_MANUAL.md) و[DEV_LOG.md](file:///c:/Users/Mohammed/Desktop/my-system/DEV_LOG.md) وتقرير الاختبار الحي [LIVE_E2E_ACCEPTANCE_REPORT.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/LIVE_E2E_ACCEPTANCE_REPORT.md)

---

## 1. ملخص تنفيذي وحالة الإصدار الحالي (Executive Summary)

بعد إتمام سلسلة العمليات الجراحية من `Step 0` وحتى `Stage 6-C` (الإيداع الحالي `e10c652c33fa02f04d8e4fd098946103eff68c44` على فرع `main`)، وصل النظام إلى جاهزية إنتاجية كاملة ومتحققة آلياً عبر ثلاث بوابات مستقلة، بالإضافة إلى اختبار القبول الحي الشامل عبر المتصفح:

| بوابة التحقق | النطاق والبيئة | النتيجة المعتمدة | المرجع / السجل |
| :--- | :--- | :--- | :--- |
| **حزمة اختبارات الباك إند (`pytest -v`)** | بيئة SQLite المحلية (26 اختباراً: 25 اختباراً نشطاً + تخطي اختبار PG محلياً عند غياب `DATABASE_URL`) | **25 passed, 1 skipped** (100% نجاح لاختبارات SQLite) | إيداع `e10c652` + تشغيل GitHub `backend-tests` (`46069588674`) |
| **التحقق الكامل على PostgreSQL 16** | حاوية `postgres:16-alpine` عبر `asyncpg` في وظيفة CI `postgres-verification` (`tests/test_stage6_c_postgres.py`) | **`completed / success`** (تشمل `create_all`, `alembic stamp/downgrade/upgrade`, `lifespan`, `login`, الورديات، الحجز، السند، الإلغاء، لوحة التحكم، والتقارير التسعة) | تشغيل GitHub Actions رقم `46069588674` |
| **فحص وبناء الواجهة الأمامية** | `tsc -b && vite build` (في `frontend/`) | **`completed / success`** (بدون أخطاء TypeScript أو بناء) | تشغيل GitHub `frontend-build` (`46069588674`) + `npm run build` محلياً |
| **الاختبار الحي الشامل (`E2E`)** | المتصفح الحقيقي Chrome DevTools عبر المراحل 1 إلى 6 مع مراقبة `Console` و`Network` | **ناجح بنسبة 100%** بعد معالجة 4 إصلاحات سريعة (`Hotfix 1–4`) وبفارق وردية `0.00` للعملات الثلاث | [LIVE_E2E_ACCEPTANCE_REPORT.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/LIVE_E2E_ACCEPTANCE_REPORT.md) (`9b49c33`) |

> **ملاحظة ما قبل الإطلاق الوحيدة:** بقيت خطوة تحقق يدوية وحيدة في موقع العمل وهي اختبار طباعة التذكرة الحرارية الفعلية (`80mm × 60mm`) على الورق من الطابعة الحرارية المستهدفة.

---

## 2. الجدول الزمني الكامل للمراحل الجراحية (Step 0 → Stage 6-C)

### 2.1 المرحلة التمهيدية — `Step 0`: الحوكمة، تنظيف الجذر، وتوحيد المرجعية
- **(أ) المشكلة / الهدف:** وجود وثائق متضاربة في الجذر، وقاعدة بيانات مكررة في الجذر، وغياب دستور هندسي صارم للتحقق وتوثيق اللغة العربية.
- **(ب) التعديلات المنفذة:**
  - اعتماد دستور القواعد الصارمة العالمي وقواعد المشروع المحلية في `GEMINI.md` و`.agent/rules/project-rules.md`.
  - توحيد المرجع الرسمي للنظام في [ARP_COMPLETE_SYSTEM_MANUAL.md](file:///c:/Users/Mohammed/Desktop/my-system/ARP_COMPLETE_SYSTEM_MANUAL.md) و[DEV_LOG.md](file:///c:/Users/Mohammed/Desktop/my-system/DEV_LOG.md).
  - حذف الوثائق المتضاربة القديمة وقاعدة `arp.db` الفارغة من الجذر، وتنظيم سكربتات الاختبار داخل `backend/tests/`.
- **(ج) الملفات المتأثرة:** `GEMINI.md`, `.agent/rules/project-rules.md`, `DEV_LOG.md`, `ARP_COMPLETE_SYSTEM_MANUAL.md`, وتنظيف الجذر.
- **(د) أثر قاعدة البيانات / Alembic:** حصر قاعدة التطوير المحلية في `backend/arp.db` دون تغييرات على المخطط.
- **(هـ) أرقام الإيداع:** `cad10a1` (نقطة التفتيش قبل التنظيف) ← `740150c` ← `8bdf477`.

---

### 2.2 المرحلة الجراحية 1 — `Stage 1`: إصلاح أعطال التوافق والتشغيل الحرجة
- **(أ) المشكلة / الهدف:** أعطال تشغيل فورية ناجمة عن تباين أسماء الحقول والـ `Enums` بين الخادم والواجهة، وعدم ثبات مسار قاعدة البيانات، ونقص دالة طباعة السند المالي.
- **(ب) التعديلات المنفذة:**
  - تثبيت مسار قاعدة البيانات المطلق عبر `BASE_DIR` في `backend/app/core/config.py` لمنع توليد `arp.db` في الجذر.
  - توحيد حقل سبب الإلغاء في `BookingCancelRequest` لدعم `reason` و`cancellation_reason`، وإضافة `generate_financial_voucher_html` في `print_service.py`.
  - توحيد قيم `PassportType` (`new|renewal|lost|damaged`) و`PaymentMethod` (`cash|bank_transfer|check`) وحقل `reference_number` وفلتر `booking_type`، وربط التذاكر غير المسددة بمسار `/bookings/unpaid` وعرض اسم المستخدم الفعلي في `/settings/audit-logs`.
  - استبدال كلاسات Tailwind v4 الديناميكية في `BookingDashboard` و`ShiftWidget` وتثبيت `<ToastContainer />` في `App.tsx`.
- **(ج) الملفات المتأثرة:** `backend/app/core/config.py`, `backend/app/schemas/booking.py`, `backend/app/services/print_service.py`, `backend/app/api/routes/settings.py`, `frontend/src/App.tsx`, `frontend/src/components/booking/BookingDashboard.tsx`, `frontend/src/components/finance/ShiftWidget.tsx`, `frontend/src/types/index.ts`.
- **(د) أثر قاعدة البيانات / Alembic:** تثبيت المسار المحلي إلى `backend/arp.db` دون ترحيل جديد.
- **(هـ) أرقام الإيداع:** `e7008d4` (نقطة تفتيش) ← `4bce974`.

---

### 2.3 المرحلة الجراحية 2 — `Stage 2`: محرك القيد المزدوج، تعدد العملات في الأرصدة والورديات والتقارير
- **(أ) المشكلة / الهدف:** عدم مزامنة أرصدة الموردين، وتأثير الحجوزات والسندات الملغاة على الإحصائيات والتقارير، وحسابات الوردية وتعدد العملات في الأرصدة.
- **(ب) التعديلات المنفذة:**
  - توحيد حساب أرصدة الكيانات الأساسية (`YER`) من `debit_base` و`credit_base` عبر كافة الحسابات الفرعية، وإضافة `sync_all_entity_balances` في `accounting_service.py`.
  - توليد الحسابات الفرعية للعملات الثلاث تلقائياً عند إنشاء عميل أو مورد، ومزامنة رصيد العميل والمورد عند الحجز والإلغاء وتغيير المسار (`reroute`) مع فرض سقف الاسترداد `refund_amount <= paid_amount` وتصفير المتبقي عند الإلغاء.
  - استبعاد الحجوزات والسندات الملغاة من لوحة التحكم وكشوفات الحساب والتقارير، وتصحيح معادلة الرصيد التراكمي للمورد (`credit - debit`)، وإضافة إجراء إلغاء السند المالي (`void`) في `FinancePage.tsx`.
- **(ج) الملفات المتأثرة:** `backend/app/services/accounting_service.py`, `backend/app/api/routes/bookings.py`, `backend/app/api/routes/finance.py`, `backend/app/api/routes/customers.py`, `backend/app/api/routes/suppliers.py`, `backend/app/api/routes/dashboard.py`, `backend/app/api/routes/reports.py`, `backend/app/schemas/financial.py`, `frontend/src/pages/finance/FinancePage.tsx`, `frontend/src/components/booking/BookingDashboard.tsx`, `frontend/src/types/index.ts`.
- **(د) أثر قاعدة البيانات / Alembic:** مزامنة أرصدة الأطراف من دفتر الأستاذ العام وتضمين حقول `is_void` والوردية في الاستجابات.
- **(هـ) رقم الإيداع:** `b3cccdc`.

---

### 2.4 المرحلة الجراحية 3 — `Stage 3`: تشديد صلاحيات RBAC، نافذة الـ 24 ساعة، OCR الذكي، ونوافذ التعديل
- **(أ) المشكلة / الهدف:** الحاجة لتقييد تعديل وإلغاء الحجوزات للموظفين بزمن محدد، وتأمين إعدادات المكتب، وتحسين دقة القراءة الضوئية للجوازات، وإتاحة تعديل العملاء والموردين من الواجهة.
- **(ب) التعديلات المنفذة:**
  - تطبيق `check_employee_24h_window` في `bookings.py` لمنع الموظف من الإلغاء أو التأجيل أو تغيير المسار بعد 24 ساعة من الإنشاء وحصر الاستثناء بالمدير.
  - تأمين `GET /api/settings/office` بالمصادقة (`Depends(get_current_user)`).
  - ترقية `ocr_service.py` لدعم سطور MRZ (`P<...`) واستخراج بيانات الجواز والمدن اليمنية والأسماء العربية بأمان.
  - إضافة نافذة تعديل العميل (`PUT /api/customers/{id}`) في `CustomersPage.tsx` وشريط البحث ونافذة تعديل المورد (`PUT /api/suppliers/{id}`) في `SuppliersPage.tsx`.
- **(ج) الملفات المتأثرة:** `backend/app/api/routes/bookings.py`, `backend/app/api/routes/settings.py`, `backend/app/services/ocr_service.py`, `frontend/src/pages/customers/CustomersPage.tsx`, `frontend/src/pages/suppliers/SuppliersPage.tsx`.
- **(د) أثر قاعدة البيانات / Alembic:** لا تغييرات على المخطط.
- **(هـ) رقم الإيداع:** `714e3ce`.

---

### 2.5 المرحلة الجراحية 4 (`Stage 4-A` إلى `Stage 4-D`): المطابقة الذكية، فصل العملات، توقيت صنعاء، الأرصدة الدائنة، والتحصين الأمني
- **(أ) المشكلة / الهدف:** تداخل العملاء عند تشابه الهاتف، غياب المنطقة الزمنية الموحدة، جمع العملات في التقارير، الحاجة لإثبات قيود الحجز الكاملة والرصيد الدائن للعميل، وثغرات أمنية في إعدادات النشر ورفع الشعار.
- **(ب) التعديلات المنفذة عبر الدفعات الأربع:**
  - **`Stage 4-A` (`833e4c1`):** تحويل فهرس هاتف العميل إلى غير فريد (`ix_customers_phone_number`) وتطبيع الرقم اليمني، والمطابقة الصارمة للأسماء ومنع الوثائق الوهمية وتضارب الهوية (`409 Conflict`)، وتوحيد الصف المالي للطباعة وفحص `WEASYPRINT_AVAILABLE`، ودورة حياة الحجز (`pending`/`confirmed`)، وتحسين تغذية `Tesseract OCR`، وتسجيل أخطاء `4xx/422` مع التوقيت، وتقليل تكرار استعلامات الواجهة (`ShiftWidget` و`ReportsPage`).
  - **`Stage 4-B` (`0ce39ad`):** توحيد توقيت المكتب على صنعاء (`OFFICE_TZ = UTC+3`) في `config.py`، وفصل مجاميع العملات (`totals_by_currency`) في جميع التقارير وتصديري Excel/PDF، وتحويل تقرير المديونيات إلى `Read-Only`، وربط رسوم `DashboardPage.tsx` بالبيانات الحية، وتنظيف `UTF-8 BOM`.
  - **`Stage 4-C` (`3e53d94`):** إثبات قيد استحقاق الحجز الكامل (`BOOKING`) وقيد الدفعة المقدمة (`RECEIPT`) ودالة التسوية `backfill_historical_bookings`، وإضافة حقل `credit_applied` لاستهلاك واستعادة الرصيد الدائن تلقائياً في الحجز والإلغاء، وتقريب التحويل إلى خانتين (`0.01`) مع ترحيل فروق الصرف (`4901`/`5901`) وتفصيل كشف الحساب في `ledger_service.py` و`LedgerModal.tsx`.
  - **`Stage 4-D` (`a979d34`, `a2d3fe6`, `d89f514`):** عزل منافذ PostgreSQL (`5432`) وRedis (`6379`) وحصر `8000` محلياً في `docker-compose.yml`، واستخدام `hmac.compare_digest` في `csrf.py`، وفحص التوقيع الثنائي (`Magic Bytes`) والحجم (`2MB`) وحظر `SVG` في رفع الشعار مع عزل `STATIC_UPLOADS_DIR`، وربط أسعار الصرف الحية في `ReceiptVoucherModal.tsx`، وتوسيع سقف الاستعلامات (`1000`/`2000`)، وإضافة `ErrorBoundary.tsx`، واستعادة الشعار الرسمي (`324,985 بايت`).
- **(ج) الملفات المتأثرة:** نماذج وخدمات ومسارات الباك إند (`config.py`, `customer.py`, `booking.py`, `bookings.py`, `finance.py`, `reports.py`, `settings.py`, `accounting_service.py`, `ledger_service.py`, `print_service.py`, `export_service.py`, `ocr_service.py`, `csrf.py`, `main.py`) ومكونات الواجهة (`App.tsx`, `ErrorBoundary.tsx`, `DashboardPage.tsx`, `BookingFinancialStep.tsx`, `ReceiptVoucherModal.tsx`, `LedgerModal.tsx`, `ReportsPage.tsx`, `SettingsPage.tsx`) و`docker-compose.yml`.
- **(د) أثر قاعدة البيانات / Alembic:** إزالة التفرد عن `customers.phone_number` وإضافة `bookings.credit_applied` (رُصفا رسمياً في ترحيل `b7c8d9e0f1a2` بالمرحلة التالية).
- **(هـ) أرقام الإيداع:** `833e4c1`, `0ce39ad`, `3e53d94`, `a979d34`, `a2d3fe6`, `d89f514`.

---

### 2.6 المراحل `Stage 5-A1` إلى `Stage 5-A5`: البنية الإنتاجية، القنوات المصرفية، الورديات متعددة العملات، قفل الفترات، وتخصيص الدفعات
- **(أ) المشكلة / الهدف:** غياب ترحيلات Alembic الرسمية لمخطط المرحلة 4 وغياب النسخ الاحتياطي المتحقق منه وCI، اختلاط النقد بالتحويلات البنكية في حساب واحد، اقتصار الورديات على عملة واحدة، غياب قفل الفترة المحاسبية والمطابقة اليومية، وصعوبة تخصيص عدة فواتير في سند واحد من الواجهة.
- **(ب) التعديلات المنفذة:**
  - **`Stage 5-A1` (`81d3d05`):** ترحيل `b7c8d9e0f1a2_stage4_schema_sync.py`، وخدمة النسخ الاحتياطي `backup_service.py` (`sqlite3.backup` / `pg_dump` + `gzip` + فحص سلامة `PRAGMA integrity_check`) وسكربت `backup_db.py` ومسارات النسخ في `settings.py`، وتثبيت `postgresql-client-16` في `Dockerfile`، وحارس أسرار الإنتاج `validate_production_secrets` في `config.py`، وإعداد `pytest.ini` و`requirements-dev.txt` و`.github/workflows/ci.yml`.
  - **`Stage 5-A2` (`f9673ae`, `fb31aa8`):** إضافة حسابات البنوك والحوالات `1102-{YER,SAR,USD}` ودالة `get_payment_channel_account` لفصل `cash` (`1101` + وردية) عن `bank_transfer` و`check` (`1102` بدون اشتراط وردية)، ودعم خيارات السداد الأربعة (بما فيها `deferred`) في `BookingFinancialStep.tsx` والنماذج الخمسة.
  - **`Stage 5-A3` (`6e3108d`):** ترحيل `c9d0e1f2a3b4_multicurrency_cash_shifts.py`، وترقية `shift_service.py` (`compute_shift_currency_totals`) و`/shifts/*` و`ShiftWidget.tsx` لدعم الأرصدة والفروقات المستقلة للعملات الثلاث (`YER`, `SAR`, `USD`).
  - **`Stage 5-A4` (`fae4192`, `be15681`, `ac94e92`, `9da014e`, `2581850`):** ترحيل `d0e1f2a3b4c5_accounting_period_lock.py` لإضافة `settings.accounting_lock_date`، وحارس `assert_period_open` في `accounting_service.py`، ومساري `GET/PUT /settings/period-lock`، وتقرير `daily_reconciliation` (التقرير الثامن) في `reports.py`، وتحديثات `SettingsPage.tsx` و`ReportsPage.tsx`، إضافةً لإصلاح توافق FastAPI `Query(pattern=...)` ومعالج 422 (`jsonable_encoder`) وتحديث حزم أمان الواجهة.
  - **`Stage 5-A5` (`ebf90a4`):** إنشاء `EntityAutocomplete.tsx`، وترقية `ReceiptVoucherModal.tsx` لتخصيص عدة حجوزات في سند واحد وإبراز الفائض الدائن وسعر الصرف، وترقية `PaymentVoucherModal.tsx`، وتحميل `ticket_number` الحقيقي في `print_voucher` وعرض جدول التخصيصات وملاحظة الفائض في `print_service.py`.
- **(ج) الملفات المتأثرة:** `backend/alembic/versions/{b7c8d9e0f1a2,c9d0e1f2a3b4,d0e1f2a3b4c5}_*.py`, `backend/app/services/{backup_service,shift_service,accounting_service,print_service}.py`, `backend/app/api/routes/{bookings,finance,reports,settings}.py`, `backend/app/models/{cash_shift,settings}.py`, `backend/Dockerfile`, `.github/workflows/ci.yml`, `frontend/src/components/{common/EntityAutocomplete,finance/ShiftWidget,finance/ReceiptVoucherModal,finance/PaymentVoucherModal,booking/BookingFinancialStep}.tsx`, `frontend/src/pages/{settings/SettingsPage,reports/ReportsPage}.tsx`.
- **(د) أثر قاعدة البيانات / Alembic:** ثلاثة ترحيلات متسلسلة (`b7c8d9e0f1a2` ← `c9d0e1f2a3b4` ← `d0e1f2a3b4c5`) أضافت أعمدة العملات المتعددة للورديات وعمود `accounting_lock_date` وحسابات `1102`.
- **(هـ) أرقام الإيداع:** `81d3d05`, `f9673ae`, `fb31aa8`, `6e3108d`, `fae4192`, `be15681`, `ac94e92`, `9da014e`, `2581850`, `ebf90a4`.

---

### 2.7 المراحل `Stage 5-B` / `5-B2` / `5-B3` / `5-B4`: ترقية القطاعات، الاسم الثلاثي واللقب، فئات الطيران، اشتقاق الصرف، والطباعة الحرارية الموحدة
- **(أ) المشكلة / الهدف:** الحاجة لحجز عدة مسافرين ومقاعد دفعة واحدة دون تكرار الإدخال المالي، وتوحيد الاسم الثلاثي واللقب عبر القطاعات الأربعة، وتسعير فئات الطيران (بالغ/طفل/رضيع)، ومنع تمرير سعر صرف مزيف من العميل، وضبط الطباعة الحرارية 80mm×60mm.
- **(ب) التعديلات المنفذة:**
  - **`Stage 5-B` (`8a72e25`):** إضافة `first_middle_name`, `last_name`, `id_type` في النقل البري وإنشاء جدول `transport_infants` (ترحيل `e1f2a3b4c5d6`)، ومسار `POST /api/bookings/transport-batch`، وحجز عدة مقاعد مع سند قبض موحد، وتنسيق الطباعة الحرارية العرضية `80mm × 60mm`.
  - **`Stage 5-B2` (`e680467`, `d514f58`):** تعميم `first_middle_name` و`last_name` على الطيران والتأشيرات والجوازات وإضافة `passenger_category` (`adult|child|infant`) للطيران (ترحيل `f2a3b4c5d6e7`)، ومسار الدفعات العام الذري `POST /api/bookings/batch`، ودوال `compute_flight_passenger_category` و`_resolve_3part_name`، ومكون `SupplierAutocomplete.tsx`، وقصر الـ OCR على رقم الوثيقة وتاريخ ومحل الميلاد، وترقية نماذج الحجز الأربعة.
  - **`Stage 5-B3` (`1b00ec0`):** تجاهل أي `exchange_rate` مرسل في `AllocationItem` واشتقاقه حصرياً من جدول `ExchangeRate` على الخادم عبر `get_exchange_rate_to_yer`، وحارس منع السداد الزائد بالعملات المتقاطعة، وترقية `CustomerSearch.tsx` بدعم `onManualNameInput` عبر النماذج الخمسة، وتوحيد الخانتين العشريتين.
  - **`Stage 5-B4` (`8819154`):** تشديد `_names_compatible` في `bookings.py` وفصل العملاء في الحجوزات الجماعية (`customer_id` للمسافر الأول فقط)، وضبط التذكرة الحرارية الأفقية `80mm × 60mm` في صفحة واحدة بدون إطار مزدوج للشعار، وإصلاح الجمع الرقمي التراكمي لمبيعات اليوم في `BookingDashboard.tsx`، ونافذة طباعة جميع تذاكر الدفعة في `BookingPrintModal.tsx`، وإنشاء `PassengerNameAutocomplete.tsx`.
- **(ج) الملفات المتأثرة:** `backend/alembic/versions/{e1f2a3b4c5d6,f2a3b4c5d6e7}_*.py`, `backend/app/models/booking_details/{transport,flight,visa,passport}.py`, `backend/app/schemas/booking.py`, `backend/app/api/routes/{bookings,finance,reports}.py`, `backend/app/services/print_service.py`, ومكونات الواجهة (`FlightBookingForm`, `TransportBookingForm`, `VisaBookingForm`, `PassportBookingForm`, `ParcelBookingForm`, `BookingFinancialStep`, `BookingPrintModal`, `BookingDashboard`, `CustomerSearch`, `SupplierAutocomplete`, `PassengerNameAutocomplete`, `ReceiptVoucherModal`).
- **(د) أثر قاعدة البيانات / Alembic:** ترحيلان (`e1f2a3b4c5d6` ← `f2a3b4c5d6e7`)، إنشاء جدول `transport_infants` ليصبح المجموع **21 جدولاً** (20 جدول نموذج + `alembic_version`)، وإضافة `first_middle_name`, `last_name`, `id_type`, `passenger_category`.
- **(هـ) أرقام الإيداع:** `8a72e25`, `e680467`, `d514f58`, `1b00ec0`, `8819154`.

---

### 2.8 المرحلة الجراحية `Stage 5-C`: مكتب إصدار الجوازات ومتابعة 24–48 ساعة، تنبيهات السفر وواتساب، فلاتر التدقيق، وتقييد الدخول
- **(أ) المشكلة / الهدف:** الحاجة لتسجيل جهة إصدار الجواز ومتابعة حالة المعاملة زمنياً، وتنبيه الموظفين برحلات الـ 48 ساعة القادمة مع تذكير واتساب جاهز، وفلترة سجل التدقيق الأمني، وتشديد تقييد محاولات تسجيل الدخول مع رسالة عربية.
- **(ب) التعديلات المنفذة:**
  - إضافة `issuing_office` إلى `PassportBookingDetail` عبر ترحيل `a3b4c5d6e7f8`، ودالة `compute_passport_24_48_status` (`under_24h`, `within_48h`, `over_48h`)، وإضافة حقل جهة الإصدار في `PassportBookingForm.tsx`.
  - إضافة التقرير التاسع `passport_tracking` في `reports.py` وبطاقته في `ReportsPage.tsx`.
  - ترقية `GET /api/dashboard/alerts` في `dashboard.py` لتوليد تنبيهات الرحلات القادمة خلال 48 ساعة وتطبيع الأرقام وبناء روابط `https://wa.me/...` وعرضها في `DashboardPage.tsx`.
  - إضافة فلاتر (`action`, `table_name`, `date_from`, `date_to`, `search`) في `/settings/audit-logs` و`SettingsPage.tsx`.
  - تشديد حد معدل `POST /api/auth/login` إلى `10/minute` وإضافة `arabic_rate_limit_handler` (`429`) في `main.py`.
- **(ج) الملفات المتأثرة:** `backend/alembic/versions/a3b4c5d6e7f8_stage_5c_passport_issuing_office.py`, `backend/app/models/booking_details/passport.py`, `backend/app/schemas/booking.py`, `backend/app/api/routes/{auth,bookings,dashboard,reports,settings}.py`, `backend/main.py`, `frontend/src/components/booking/PassportBookingForm.tsx`, `frontend/src/pages/{dashboard/DashboardPage,reports/ReportsPage,settings/SettingsPage}.tsx`.
- **(د) أثر قاعدة البيانات / Alembic:** الترحيل التاسع والأخير حتى الآن (`a3b4c5d6e7f8 (head)`) بإضافة عمود `issuing_office`.
- **(هـ) رقم الإيداع:** `f7de7de`.

---

### 2.9 الاختبار الحي الشامل + الإصلاحات السريعة الأربعة (`Hotfix 1–4`)
- **(أ) المشكلة / الهدف:** التحقق الفعلي من كامل رحلة النظام في متصفح Chrome الحقيقي (`localhost:5173` + `127.0.0.1:8000`) عبر 6 مراحل تشغيلية كاملة وإصلاح أي عائق فور رصده.
- **(ب) التعديلات المنفذة (4 إصلاحات سريعة مرصودة ومُختبرة حياً):**
  1. **`Hotfix 1` (`7897b0e`):** عرض `office?.logo_data` في `Navbar.tsx`، إضافة بروكسي `/static` في `vite.config.ts`، وإضافة بطاقة النسخ الاحتياطي وتنزيلها في `SettingsPage.tsx`.
  2. **`Hotfix 2` (`1695950`):** توحيد أولوية خصم الرصيد الدائن مع الخادم في `BookingFinancialStep.tsx` ومزامنة `cost_price` عند تغيير فئة الراكب في `FlightBookingForm.tsx`.
  3. **`Hotfix 3` (`c7a1e4e`):** تمرير `currency` و`credit_applied` في `TicketSearchPage.tsx` وإظهار حقل غرامة الإلغاء وقناة الاسترداد في نافذة الإلغاء.
  4. **`Hotfix 4` (`466134b`):** ترتيب أولوية تنبيهات `/dashboard/alerts` في `dashboard.py` (`departure` ثم `passport` ثم `debt`) وإضافة زر «عرض الكل / عرض الأهم» في `DashboardPage.tsx`.
  - توثيق التقرير الحي الكامل بكل الأرقام وسجلات `Console` و`Network` في [LIVE_E2E_ACCEPTANCE_REPORT.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/LIVE_E2E_ACCEPTANCE_REPORT.md) (`9b49c33`).
- **(ج) الملفات المتأثرة:** `frontend/vite.config.ts`, `frontend/src/components/layout/Navbar.tsx`, `frontend/src/pages/{settings/SettingsPage,bookings/TicketSearchPage,dashboard/DashboardPage}.tsx`, `frontend/src/components/booking/{BookingFinancialStep,FlightBookingForm}.tsx`, `backend/app/api/routes/dashboard.py`, `docs/LIVE_E2E_ACCEPTANCE_REPORT.md`.
- **(د) أثر قاعدة البيانات / Alembic:** لا تغييرات على المخطط.
- **(هـ) أرقام الإيداع:** `7897b0e`, `1695950`, `c7a1e4e`, `466134b`, `9b49c33`.

---

### 2.10 المرحلة `Stage 6-A`: تنظيف الملفات والمكتبات المهملة + مخزن Redis لمحدّد الدخول + اختبار `429` الحقيقي
- **(أ) المشكلة / الهدف:** وجود ملفات واختبارات يدوية مهملة ومكتبة `passlib` غير المستخدمة، واعتماد `slowapi` على الذاكرة فقط دون دعم Redis في الإنتاج متعدد العمليات، وغياب اختبار ASGI حقيقي لإطلاق `429`.
- **(ب) التعديلات المنفذة:**
  - حذف النسخ الاحتياطية القديمة غير المضغوطة ومجلد `uploads` الفارغ، وحذف 5 ملفات مهملة عبر `git rm` (`BookingList.tsx`, `components/common/index.ts`, `check_db.py`, `test_full_audit.py`, `test_point1_and_print.py`).
  - إزالة `passlib[bcrypt]>=1.7.4` من `backend/requirements.txt` والإبقاء على `bcrypt>=4.1.2`.
  - تطوير `backend/app/middleware/rate_limit.py` بدالة `resolve_rate_limit_storage_uri()` لاختيار `RATE_LIMIT_STORAGE_URI` أو `REDIS_URL` عند توفره والتراجع الآمن إلى `memory://` مع `in_memory_fallback_enabled=True`.
  - إنشاء [test_stage6_a.py](file:///c:/Users/Mohammed/Desktop/my-system/backend/tests/test_stage6_a.py) لإرسال 11 طلب `POST /api/auth/login` والتحقق من `401` لأول 10 محاولات ثم `429` العربي على الحادية عشرة.
- **(ج) الملفات المتأثرة:** `backend/requirements.txt`, `backend/app/middleware/rate_limit.py`, `backend/tests/test_stage6_a.py` (جديد), وحذف 5 ملفات مهملة.
- **(د) أثر قاعدة البيانات / Alembic:** لا تغييرات على المخطط.
- **(هـ) رقم الإيداع:** `406870d`.

---

### 2.11 المرحلة `Stage 6-B`: إصلاح جمع العملات في بطاقات الملخص المالي بصفحة `/finance`
- **(أ) المشكلة / الهدف:** بطاقات الإجمالي الثلاث في `FinancePage.tsx` كانت تجمع مبالغ `YER` و`SAR` و`USD` مباشرة كأنها عملة واحدة.
- **(ب) التعديلات المنفذة:**
  - جلب أسعار الصرف الحية من `/settings/exchange-rates` بالتوازي مع `/finance/transactions` وحفظها في `ratesToYer`.
  - استبدال الجمع المباشر بدالة `summarizeByCurrency` لتفصيل كل عملة (`byCurrency`) وحساب المعادل الإجمالي بالريال اليمني (`totalYer`) عبر `formatMoney` وعرض شارات التفصيل لكل عملة داخل البطاقات الثلاث.
- **(ج) الملفات المتأثرة:** `frontend/src/pages/finance/FinancePage.tsx`.
- **(د) أثر قاعدة البيانات / Alembic:** لا تغييرات على المخطط.
- **(هـ) رقم الإيداع:** `1825bf1`.

---

### 2.12 المرحلة `Stage 6-C`: التوافق الكامل مع PostgreSQL والتحقق الآلي في CI
- **(أ) المشكلة / الهدف:** وجود صياغة خاصة بـ SQLite (`INSERT OR IGNORE` و`1` بدل Boolean) في أول ترحيل `0dbfa8a9c1fc`، وغياب التحقق الآلي الفعلي على `PostgreSQL 16` في GitHub Actions.
- **(ب) التعديلات المنفذة:**
  - تحديث [0dbfa8a9c1fc_refactor_erp_double_entry.py](file:///c:/Users/Mohammed/Desktop/my-system/backend/alembic/versions/0dbfa8a9c1fc_refactor_erp_double_entry.py) لاكتشاف لهجة `postgresql` واستخدام `ON CONFLICT ... DO NOTHING` والقيم المنطقية الصريحة `True` وفحص وجود جدولي `customers` و`suppliers` عبر `sa.inspect(conn)`.
  - إنشاء [test_stage6_c_postgres.py](file:///c:/Users/Mohammed/Desktop/my-system/backend/tests/test_stage6_c_postgres.py) للتحقق على `PostgreSQL 16 (asyncpg)` من: `Base.metadata.create_all` (مسار التثبيت الإنتاجي الجديد)، ثم فحص `ScriptDirectory.get_current_head() == "a3b4c5d6e7f8"` ودورة `alembic stamp head -> downgrade -1 -> upgrade head`، ثم `lifespan` و`login` وفلاتر سجل التدقيق ودورة كاملة (فتح وردية ← حجز طيران ← سند قبض مخصص ← إلغاء حجز ← إغلاق وردية) ولوحة التحكم وجميع التقارير التسعة مع صرامة `GROUP BY` في PostgreSQL.
  - إضافة وظيفة `postgres-verification` بخدمة `postgres:16-alpine` في [.github/workflows/ci.yml](file:///c:/Users/Mohammed/Desktop/my-system/.github/workflows/ci.yml).
- **(ج) الملفات المتأثرة:** `backend/alembic/versions/0dbfa8a9c1fc_refactor_erp_double_entry.py`, `backend/tests/test_stage6_c_postgres.py` (جديد), `.github/workflows/ci.yml`.
- **(د) أثر قاعدة البيانات / Alembic:** تثبيت التوافق الثنائي SQLite/PostgreSQL في `0dbfa8a9c1fc` وتوثيق أن التثبيت الإنتاجي الجديد يعتمد `Base.metadata.create_all` بينما تُستخدم Alembic لترقية القواعد القائمة فقط.
- **(هـ) أرقام الإيداع:** `bcb126c` ← `e10c652` (اجتياز كافة وظائف CI الثلاث بنجاح كامل في التشغيل رقم `46069588674`).
