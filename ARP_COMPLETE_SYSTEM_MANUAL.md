# الوثيقة الهندسية والمرجعية الشاملة لنظام ARP (الإصدار الموحّد 4.7 — ما بعد إتمام Stage 7-C3)

- **آخر تحديث:** `2026-12-25`
- **الإصدار المرجعي الحالي:** `v4.7.1 Auto-Migrate & Cancel-Audit (Post Stage 7-C3.1)`
- **وثائق السجل والقبول المرتبطة:** [SURGICAL_STAGES_COMPLETE_RECORD.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/SURGICAL_STAGES_COMPLETE_RECORD.md) | [LIVE_E2E_ACCEPTANCE_REPORT.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/LIVE_E2E_ACCEPTANCE_REPORT.md) | [DEV_LOG.md](file:///c:/Users/Mohammed/Desktop/my-system/DEV_LOG.md)

## Advanced Reservation Platform — منصة الحجوزات المتقدمة (عالم النقل)

## 1. نظرة عامة على النظام (System Overview)

**نظام ARP (Advanced Reservation Platform)** هو نظام تخطيط موارد مؤسسية وحجوزات (Travel ERP) مصمم لمكاتب السفر والسياحة والنقل البري وتخليص المعاملات والشحن. يجمع النظام بين إدارة **5 قطاعات تشغيلية للحجوزات** (مع دعم الحجز الجماعي الذري لعدة مسافرين أو مقاعد والاسم الثلاثي واللقب وفئات ركاب الطيران) وبين **محرك محاسبي متكامل بالقيد المزدوج (Double-Entry Ledger)** متعدد العملات (`YER`, `SAR`, `USD`)، مع فصل حسابات الصندوق النقدي (`1101`) عن البنوك والحوالات (`1102`)، وإدارة الورديات النقدية متعددة العملات (`Cash Shifts`)، وقفل الفترات المحاسبية، وتخصيص السداد المتقاطع (`Cross-Currency Allocations`) باشتقاق أسعار الصرف من الخادم وتقريب صارم إلى خانتين عشريتين (`0.01`)، واستهلاك واستعادة الرصيد الدائن المتاح للعميل تلقائياً (`credit_applied`)، وتوحيد المنطقة الزمنية للمكتب على توقيت صنعاء (`UTC+3`).

## 2. المكدس التقني الفعلي المعتمد (Verified Tech Stack)

### 2.1 الواجهة الخلفية (`backend/`)

* **الإطار واللغة:** `Python 3.11+` (تم التحقق على `3.11` في CI و`3.13` محلياً) مع `FastAPI >= 0.110.0` وخادم `Uvicorn`، مع معالجات استثناءات مركزية تسجل أخطاء `4xx` و`422` بالتوقيت الدقيق مع الحفاظ على ترويسات الاستجابة واستخدام `jsonable_encoder`.

* **قاعدة البيانات والـ ORM:** `SQLAlchemy >= 2.0.28` (نمط غير متزامن بالكامل `AsyncSession`)، مع محرك `aiosqlite` للتطوير المحلي (`backend/arp.db`) و`asyncpg >= 0.29.0` لقاعدة بيانات `PostgreSQL 16` في الإنتاج (مع عزل المنافذ الداخلية `5432` و`6379` واعتماد متغيرات البيئة في `.env`).

* **إدارة الترحيلات والنسخ الاحتياطي:**
  * `Alembic >= 1.13.0`: سلسلة ترحيلات رسمية من 13 مراجعة حتى الرأس `e7f8a9b0c1d2 (head)`. **ابتداءً من `v4.7.1` (`Stage 7-C3.1`)** تنفّذ حاوية الإنتاج سكربت `backend/scripts/migrate_on_start.py` تلقائياً قبل إقلاع `uvicorn` (`CMD ["sh", "-c", "python scripts/migrate_on_start.py && exec uvicorn ..."]`)، ولم يعد الأمر اليدوي `alembic upgrade head` مطلوباً عند النشر. يعالج السكربت 3 حالات آمنة تحت قفل استشاري على PostgreSQL (`pg_advisory_lock`): (1) **قاعدة فارغة:** `Base.metadata.create_all` ثم `alembic stamp head`؛ (2) **قاعدة مختومة أقدم:** نسخة احتياطية إلزامية على PostgreSQL (`create_database_backup` — يتوقف الترحيل إن فشلت) ثم `alembic upgrade head`؛ (3) **قاعدة قديمة غير مختومة:** اكتشاف خط الأساس عبر `REVISION_MARKERS` (أحدث مراجعة تتحقق علامتها وجميع الأقدم منها بدءاً من `b7c8d9e0f1a2`)، وإن لم تتحقق `b7c8d9e0f1a2` يُرفض الإقلاع دون أي تعديل، وإلا نسخة احتياطية ثم `stamp` ثم `upgrade head`. للطوارئ فقط يمكن تخطيه عبر `ARP_SKIP_AUTO_MIGRATE=1`.
  * خدمة النسخ الاحتياطي المزدوج (`backup_service.py`): تدعم `sqlite3.backup()` و`pg_dump` (`postgresql-client-16` في Docker) مع ضغط `gzip` وفحص السلامة الآلي (`PRAGMA integrity_check` وعدد الجداول والسجلات) في `backend/backups/`.

* **الأمان والمصادقة:**
  * تشفير كلمات المرور: `bcrypt >= 4.1.2` مباشرةً (تمت إزالة مكتبة `passlib` المهملة في `Stage 6-A`).
  * حارس أسرار الإنتاج (`validate_production_secrets` في `config.py`) ومنع المستخدمين الافتراضيين في الإنتاج (`seed_initial_data` في `main.py`): يمنع التشغيل في `ENVIRONMENT=production` بمفاتيح افتراضية أو أقصر من 24 حرفاً، ويمنع بقاء كلمات المرور الافتراضية (`admin123`/`employee123`/`accountant123`) أو إنشاء حسابات تجريبية، ويشترط ضبط `INITIAL_ADMIN_USERNAME` و`INITIAL_ADMIN_PASSWORD` (12 حرفاً على الأقل) عند التهيئة الأولى.
  * رموز الجلسات والكوكيز: `PyJWT >= 2.9.0` مخزنة حصراً داخل `HttpOnly Cookies` (`access_token` و`refresh_token`)، مع التحكم في خاصية `Secure` عبر `COOKIE_SECURE` (`false` محلياً عبر HTTP، و`true` عند التشغيل عبر HTTPS فقط).
  * حماية تزوير الطلبات: `CSRFMiddleware` بنمط `Double-Submit Cookie` (`csrf_token` + ترويسة `X-CSRF-Token`) مع مقارنة زمنية ثابتة آمنة عبر `hmac.compare_digest` وترميز `UTF-8`.
  * تقييد معدل الطلبات (`rate_limit.py`): `slowapi >= 0.1.9` (`100/minute` عام، و**`10/minute`** لمسار `/api/auth/login` مع معالج `arabic_rate_limit_handler` برمز `429` العربي)، ويدعم تلقائياً مخزن `Redis` عبر `RATE_LIMIT_STORAGE_URI` أو `REDIS_URL` في الإنتاج مع التراجع التلقائي إلى `memory://` محلياً (`in_memory_fallback_enabled=True`).
  * تهريب مخرجات الطباعة والتصدير: تطبيق `html.escape(..., quote=True)` على القيم الديناميكية في `print_service.py` (مع `SafeHtml` للسياسات الثابتة فقط) و`export_service.py` لمنع حقن HTML/XSS.
  * رموز استعادة كلمة المرور: `itsdangerous >= 2.1.2` (صلاحية الرمز 3600 ثانية = ساعة واحدة) مع إرسال البريد عبر `aiosmtplib`.
  * فحص المرفوعات: فحص الحجم الأقصى (`2MB`) والتوقيع الثنائي الفعلي (`Magic Bytes`) لصور الشعار (`PNG/JPEG/WEBP`) وحظر ملفات `SVG` لمنع ثغرات `Stored XSS`، مع عزل مسار الرفع عبر `STATIC_UPLOADS_DIR`.

* **المطبوعات والتقارير والـ OCR:**
  * الطباعة وتوليد PDF: `WeasyPrint >= 61.0` مع خطوط `Cairo-Regular.ttf` و`Cairo-Bold.ttf` المحلية، وفحص توفر `WEASYPRINT_AVAILABLE` لتفعيل الحفظ القياسي عبر المتصفح (`Save as PDF`) تلقائياً عند غياب مكتبات النظام، مع اعتماد مقاس **`210mm × 73mm`** (بهامش `0`) لكلٍّ من تذاكر الحجز الخمس وسندات القبض والصرف المالية في الوضع الحراري: الشعار بارتفاع `15.5mm` (بدون إطار مزدوج)، اسم المكتب `14pt` عريض، العنوان `15pt` عريض، قيم الجدول `9.5pt` عريض، التسميات `7.5pt`، السياسات `6.5pt`، التذييل `8pt`، مع تدفق التخصيصات المتعددة في السندات عبر `thead { display: table-header-group }`. وفي وضع `A4 landscape` (هامش `10mm`) يُعتمد الشعار `24.5mm`، العنوان `20pt`، قيم الجدول `12pt` عريض، والتذييل `10pt`. وتُستخدم مكتبة `pypdf >= 4.0.0` في حزمة التطوير (`backend/requirements-dev.txt`) لاختبارات التحقق من الأحجام ومنع القصّ الصامت دون إضافتها لمتطلبات الإنتاج.
  * تصدير الجداول: `openpyxl >= 3.1.2` مع فصل مجاميع العملات والمعادل بالريال اليمني.
  * القراءة الضوئية للوثائق: `pytesseract >= 0.3.10` + `Pillow` مع الكشف التلقائي عن مسار التثبيت على Windows، ودعم MRZ (`P<...`)، وقصر استخراج الـ OCR على رقم الوثيقة وتاريخ الميلاد ومحل الميلاد لإلزام إدخال الاسم الثلاثي واللقب يدوياً بدقة.

### 2.2 الواجهة الأمامية (`frontend/`)

* **الإطار واللغة:** `React 18.3.1` + `TypeScript 5.6.3` + أداة البناء `Vite >= 6.4.4` (مع بروكسي `/api` و`/static` في بيئة التطوير، وتغطية التطبيق بالكامل بمكوّن `ErrorBoundary.tsx`).

* **التصميم والتنسيق:** `Tailwind CSS v4.0.0` عبر `@tailwindcss/vite` (جميع المكونات المشتركة مبنية يدوياً في `src/components/common/` ومنها `EntityAutocomplete`, `SupplierAutocomplete`, `PassengerNameAutocomplete`, `CustomerSearch`).

* **إدارة الحالة العامة:** `Zustand 5.0.3` عبر 3 مخازن (`authStore.ts`, `settingsStore.ts`, `uiStore.ts`).

* **النماذج والتحقق:** `React Hook Form 7.54.2` + `Yup 1.6.1` + `@hookform/resolvers`.

* **الرسوم البيانية والأيقونات:** `Recharts 2.15.0` + `lucide-react 0.475.0`.

* **الاتصال بالخادم:** `Axios 1.7.9` (`src/services/api.ts`) مزود بـ Interceptors لإرفاق `X-CSRF-Token` وتجديد الجلسة تلقائياً عند استلام `401`.

## 3. مصفوفة الصلاحيات والأدوار (RBAC Matrix)

تُفرض الصلاحيات من الخادم عبر `backend/app/api/deps.py` (`require_admin`, `require_accountant_or_admin`, `require_booking_role`, `require_reroute_role`) وفي الواجهة عبر `ProtectedRoute.tsx`:

| الوحدة / الصلاحية | مدير النظام (`admin`) | المحاسب (`accountant`) | الموظف (`employee`) |
| :--- | :--- | :--- | :--- |
| **لوحة التحكم (`/dashboard`)** | شاملة (المبيعات، التكاليف، الأرباح، تنبيهات السفر 48س/الجوازات/الديون وواتساب) | شاملة (المبيعات، التكاليف، الأرباح، التنبيهات وواتساب) | مبيعات وحجوزات الموظف نفسه فقط بدون تكاليف أو أرباح، مع التنبيهات الخاصة بنطاقه |
| **حقل سعر التكلفة (`cost_price`)** | متاح في الإدخال والعرض والتقارير | متاح في الإدخال والعرض والتقارير | **محذوف كلياً من استجابة الخادم (`BookingEmployeeResponse`) ومن شجرة `DOM`** |
| **الحجوزات الخمسة (`/bookings`)** | إنشاء فردي وجماعي (`batch`/`transport-batch`)، عرض الكل، رفع طلب إلغاء أو `cancel-now` (اعتماد ذاتي)، اعتماد/رفض طلبات الإلغاء، تأجيل، تغيير مسار، طباعة جماعية | عرض ومراجعة الأثر المالي والقيود + تعديل التكلفة والمورد + تغيير المسار المالي بعد 24 ساعة + اعتماد/رفض طلبات الإلغاء (مع منع الاعتماد الذاتي) | إنشاء فردي وجماعي، عرض حجوزاته أو البحث التام برقم التذكرة (`by-ticket`)، تأجيل وتغيير مسار غير مالي لأي حجز في أي وقت، تعديل مسار مالي خلال 24 ساعة من الإنشاء فقط، ورفع طلب إلغاء لأي حجز أو صرف طلب معتمد بوردية مفتوحة |
| **السندات المالية والورديات (`/finance`)** | كامل الصلاحيات (قبض متعدد، صرف، مصروف، إلغاء سند عكسي، ورديات 3 عملات) | كامل الصلاحيات (قبض متعدد، صرف، مصروف، إلغاء سند عكسي، ورديات 3 عملات) | فتح/إغلاق ورديته النقدية متعددة العملات وإصدار سندات قبض مرتبطة بحجوزاته |
| **العملاء (`/customers`)** | إضافة، تعديل، بحث، كشف حساب | إضافة، تعديل، بحث، كشف حساب | إضافة، بحث، عرض |
| **الموردون (`/suppliers`)** | إضافة، تعديل، بحث، كشف حساب | إضافة، تعديل، بحث، كشف حساب | قراءة القائمة لأغراض اختيار المورد في الحجز فقط |
| **التقارير (`/reports`)** | جميع **التقارير الـ 9** (بما فيها `daily_reconciliation` و`passport_tracking`) + كشف الحساب (`Ledger v3`) | جميع **التقارير الـ 9** + كشف الحساب (`Ledger v3`) | **تقرير الحجوزات التفصيلي الخاص به فقط** (`employee_id` مفروض من الخادم) |
| **الإعدادات والمستخدمون (`/settings`)** | كامل الصلاحيات (بيانات المكتب، الشعار، الصرف، المستخدمون، سجل التدقيق وفلاتره، النسخ الاحتياطي وتنزيله، قفل الفترة المحاسبية) | قراءة تاريخ قفل الفترة فقط (`GET /period-lock`) عبر الواجهة | غير مصرح بالإدارة |

## 4. هيكلة قاعدة البيانات والجداول الـ 22 الفعلية والترحيلات (Database Schema & Alembic)

### 4.1 تسلسل ترحيلات Alembic (الرأس الحالي: `e7f8a9b0c1d2`)

| المراجعة (`revision`) | السابق (`down_revision`) | الغرض الأساسي |
| :--- | :--- | :--- |
| `0dbfa8a9c1fc` | `None` | تأسيس جداول القيد المزدوج (`accounts`, `journal_entries`, `journal_entry_lines`) وترحيل الأرصدة الافتتاحية (محدّث في `6-C` لدعم `ON CONFLICT DO NOTHING` في PostgreSQL). |
| `a57c57d255c0` | `0dbfa8a9c1fc` | إضافة `birth_place` في `transport_booking_details` و`logo_data` في `settings`. |
| `655210f0992f` | `a57c57d255c0` | إضافة `cash_shifts`, `voucher_allocations`, وحقول الإلغاء `is_void` في `financial_transactions`. |
| `b7c8d9e0f1a2` | `655210f0992f` | مزامنة مخطط المرحلة الرابعة (فهرس `ix_customers_phone_number` غير الفريد + عمود `bookings.credit_applied`). |
| `c9d0e1f2a3b4` | `b7c8d9e0f1a2` | حقول تعدد العملات (`SAR`/`USD`) للورديات النقدية في `cash_shifts`. |
| `d0e1f2a3b4c5` | `c9d0e1f2a3b4` | إضافة عمود قفل الفترة المحاسبية `accounting_lock_date` في جدول `settings`. |
| `e1f2a3b4c5d6` | `d0e1f2a3b4c5` | إضافة `first_middle_name`, `last_name`, `id_type` في النقل البري وإنشاء جدول `transport_infants`. |
| `f2a3b4c5d6e7` | `e1f2a3b4c5d6` | تعميم `first_middle_name` و`last_name` على الطيران والتأشيرات والجوازات + `passenger_category` في الطيران. |
| `a3b4c5d6e7f8` | `f2a3b4c5d6e7` | إضافة عمود `issuing_office` في `passport_booking_details`. |
| `b4c5d6e7f8a9` | `a3b4c5d6e7f8` | إنشاء جدول سجل تغييرات أسعار الصرف `exchange_rate_history`. |
| `c5d6e7f8a9b0` | `b4c5d6e7f8a9` | إضافة الفهرس الفريد الجزئي `uq_cash_shift_one_open_per_user` على `cash_shifts` لضمان وردية مفتوحة واحدة لكل مستخدم. |
| `d6e7f8a9b0c1` | `c5d6e7f8a9b0` | إضافة حقلي `last_modified_by` و`last_modified_at` إلى `bookings` لتتبع التعديلات المشتركة بين الموظفين. |
| `e7f8a9b0c1d2` *(head)* | `d6e7f8a9b0c1` | إنشاء جدول `cancellation_requests` وفهرسه الجزئي الفريد `uq_cancellation_one_open_per_booking`. |

> **سياسة التثبيت والترقية:** في التثبيت الإنتاجي الجديد على قاعدة PostgreSQL فارغة يعتمد التطبيق على `Base.metadata.create_all` في `lifespan`؛ بينما تُستخدم سلسلة Alembic أعلاه لترقية قواعد البيانات القائمة وتدقيق سلامة المخطط (`stamp` / `downgrade` / `upgrade`).

### 4.2 جداول الهوية والإعدادات والرقابة

1. **`users`**: بيانات المستخدمين، الأدوار (`admin`, `employee`, `accountant`)، حالة التفعيل (`is_active`)، عداد المحاولات الفاشلة (`failed_login_attempts`)، القفل المؤقت (`locked_until`)، و`refresh_token`.
2. **`settings`**: هوية المكتب (`office_name`, `tagline`, `address`, `phone_numbers`, `email`, `website`, `default_currency`, `footer_text`)، الشعار (`logo_image_url`, `logo_data` بصيغة Base64)، وحقل قفل الفترة المحاسبية **`accounting_lock_date`** (يُعرض في مسار `/settings/period-lock` مع حالة `is_locked` المشتقة).
3. **`exchange_rates`**: أسعار الصرف المعتمدة بين العملات (`from_currency`, `to_currency`, `rate` > 0 مع منع تساوي العملتين).
4. **`exchange_rate_history`**: سجل التدقيق التاريخي لتغييرات أسعار الصرف (`from_currency`, `to_currency`, `old_rate`, `new_rate`, `changed_by`, `changed_at`).
5. **`reference_counters`**: العدادات الذرية الـ 10 لتوليد الأرقام التسلسلية بصيغة `{PREFIX}-{XXXX}` باستخدام قفل `SELECT ... FOR UPDATE`:
   * الحجوزات: `FL` (طيران)، `TR` (نقل بري)، `VI` (تأشيرات)، `PA` (جوازات)، `PR` (طرود).
   * المالية والمحاسبة: `RC` (سند قبض)، `PY` (سند صرف)، `EX` (مصروف)، `JE` (قيد يومية)، `SH` (وردية نقدية).
6. **`audit_logs`**: السجل الرقابي غير القابل للتعديل (`user_id`, `action`, `table_name`, `record_id`, `old_data`, `new_data`, `ip_address`, `user_agent`, `timestamp`).

### 4.3 جداول الأطراف والحجوزات الخمسة وتفاصيلها

7. **`customers`**: بيانات العملاء (`name`, `phone_number` بفهرس غير فريد `ix_customers_phone_number` مع تطبيع مفتاح اليمن إلى 9 أرقام محلية ودعم مشاركة الهاتف مع المطابقة الصارمة للأسماء, `email`, `passport_number`, `id_number`, `nationality`, `address`, `balance`) مع إرجاع `credit_balances` للعملات الثلاث.
8. **`suppliers`**: بيانات الموردين وشركات الطيران والنقل (`name`, `contact_person`, `phone_number`, `service_type`, `address`, `balance`).
9. **`bookings`**: الجدول الأب لجميع الحجوزات (`booking_id`, `ticket_number`, `type`, `customer_id`, `employee_id`, `supplier_id`, `cost_price`, `selling_price`, `paid_amount`, `credit_applied`, `remaining_amount`, `currency`, `status`: `pending|confirmed|cancelled`, `cancelled_at`, `cancelled_by`, `cancellation_reason`, `refund_amount`).
10. **`flight_booking_details`**: تفاصيل الطيران (`airline_company`, `flight_number`, `departure_airport`, `arrival_airport`, `departure_date`, `departure_time`, `return_date`, `return_time`, `ticket_type`, `allowed_weight`, `passenger_name`, **`first_middle_name`**, **`last_name`**, **`passenger_category`** [`adult|child|infant`], `passenger_phone`, `passport_number`, `birth_date`, **`birth_place`**, `passport_image_url`).
11. **`transport_booking_details`**: تفاصيل النقل البري (`transport_company`, `departure_station`, `arrival_station`, `travel_date`, `travel_time`, `passenger_name`, **`first_middle_name`**, **`last_name`**, `passenger_phone`, **`id_type`**, `id_number`, `birth_date`, **`birth_place`**, `id_image_url`) — *بدون حقل `seat_number`*.
12. **`transport_infants`**: جدول الرضع المرافقين في النقل البري (`booking_id`, `full_name`, `id_type`, `id_number`, `birth_date`, `created_at`) — يظهرون في التقارير الإدارية ويُحجبون من تذكرة الطباعة الحرارية.
13. **`visa_booking_details`**: تفاصيل التأشيرات (`visa_type`, `application_date`, `applicant_name`, **`first_middle_name`**, **`last_name`**, `applicant_phone`, `passport_number`, `birth_date`, **`birth_place`**, `passport_image_url`) — *بدون حقول `country`, `duration`, `expected_issue_date`*.
14. **`passport_booking_details`**: تفاصيل الجوازات (`passport_type`: `new|renewal|lost|damaged`, `priority`: `normal|urgent`, **`issuing_office`**, `application_date`, `expected_delivery_date`, `applicant_name`, **`first_middle_name`**, **`last_name`**, `applicant_phone`, `id_number`, `birth_date`, **`birth_place`**, `id_image_url`).
15. **`parcel_booking_details`**: تفاصيل شحن الطرود (`sender_name`, `sender_phone`, `receiver_name`, `receiver_phone`, `delivery_destination`, `parcel_type` نص حر, `weight`, `content_description`, `shipping_date`) — *بدون حقل `quantity`*.

### 4.4 جداول المنظومة المحاسبية (Double-Entry ERP) والورديات

16. **`accounts`**: دليل الحسابات الشجري (`code` فريد، `name`, `account_type`: `ASSET|LIABILITY|EQUITY|REVENUE|EXPENSE`, `currency`: `YER|SAR|USD`, `entity_type`: `CUSTOMER|SUPPLIER|NONE`, `entity_id`).
    * الحسابات الأساسية: الصندوق النقدي (`1101-{CURR}`)، **البنوك والحوالات (`1102-{CURR}`)**، مبيعات الحجوزات (`4101-{CURR}`)، رسوم الإلغاء (`4201-{CURR}`)، تكلفة المبيعات (`5101-{CURR}`)، المصروفات التشغيلية (`5201-{CURR}`)، الأرباح المبقاة (`3101-YER`)، فروق الصرف والتقريب (`4901-{CURR}` و`5901-{CURR}`).
    * الحسابات الفرعية التلقائية: لكل عميل `1201-CUST-{ID}-{CURR}` ولكل مورد `2101-SUPP-{ID}-{CURR}` بالعملات الثلاث.
17. **`journal_entries`**: رأس قيد اليومية العام (`entry_number`, `date`, `reference_type`: `BOOKING|BOOKING_BACKFILL|RECEIPT|PAYMENT|EXPENSE|CANCEL|REROUTE|VOID|OPENING`, `reference_id`, `currency`, `exchange_rate`, `description`, `is_posted`).
18. **`journal_entry_lines`**: أسطر قيد اليومية (`journal_entry_id`, `account_id`, `debit`, `credit`, `debit_base`, `credit_base`) محمية بقيد `CheckConstraint: (debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)`.
19. **`cash_shifts`**: الورديات النقدية متعددة العملات (`shift_number`, `user_id`, `opened_at`, `closed_at`, `starting_balance`, **`starting_balance_sar`**, **`starting_balance_usd`**, `ending_balance_system`, **`ending_balance_system_sar`**, **`ending_balance_system_usd`**, `ending_balance_actual`, **`ending_balance_actual_sar`**, **`ending_balance_actual_usd`**, `difference`, **`difference_sar`**, **`difference_usd`**, `status`: `open|closed`, `closing_notes`).
20. **`financial_transactions`**: السندات والحركات المالية (`transaction_id`, `type`: `payment_in|payment_out|expense`, `entity_type`, `entity_id`, `amount`, `currency`, `payment_method`: `cash|bank_transfer|check`, `reference_number`, `expense_type`, `notes`, `transaction_date`, `booking_id`, `shift_id`, `is_void`, `voided_at`, `voided_by_id`, `void_reason`, `reversal_je_number`).
21. **`voucher_allocations`**: تخصيص السندات على التذاكر (`voucher_id`, `booking_id`, `allocated_amount`, `target_currency`, `exchange_rate`, `allocated_in_booking_currency`).
22. **`alembic_version`**: تتبع إصدار ترحيل قاعدة البيانات (`b4c5d6e7f8a9`).

## 5. المسارات البرمجية المعتمدة (Canonical REST API Endpoints)

*(المتحقق منها مباشرةً في `backend/main.py` وملفات `backend/app/api/routes/*.py`: **81 مساراً** عبر 10 موجهات + نقطة الفحص الصحي `GET /api/health`)*

### 5.1 الصحة والمصادقة (`/api/health` و`/api/auth`)

* `GET /api/health` — فحص جاهزية التطبيق (`status`, `app`, `version`).
* `POST /api/auth/login` — تسجيل الدخول وإصدار الكوكيز و`csrf_token` (مقيّد بـ **`10/minute`**).
* `POST /api/auth/refresh` — تجديد `access_token` عبر `refresh_token`.
* `POST /api/auth/logout` — تسجيل الخروج وإتلاف الجلسة.
* `GET /api/auth/me` — بيانات المستخدم الحالي.
* `POST /api/auth/forgot-password` و`POST /api/auth/reset-password` — استعادة كلمة المرور.

### 5.2 الحجوزات والدفعات والبحث الموحد (`/api/bookings`)

* `POST /api/bookings/` — إنشاء حجز فردي جديد (مع إنشاء العميل/المورد وحساباتهما وتوليد قيد اليومية وسند القبض المبدئي حسب القناة).
* `POST /api/bookings/transport-batch` — إنشاء دفعة مقاعد نقل بري متعددة ذرياً مع الرضع المرافقين وسند قبض موحد.
* `POST /api/bookings/batch` — المسار الذري العام لإنشاء دفعات الحجز المتعددة (طيران بفئات تسعير، نقل بري، تأشيرات، جوازات) مع فصل العملاء المستقلين وسند قبض موحد.
* `GET /api/bookings/unpaid` — جلب الحجوزات غير المسددة بالكامل لعميل محدد (`customer_id`).
* `GET /api/bookings/search` — محرك البحث الموحد عن التذاكر (`q_name`, `q_number`, `q_ticket`, النوع، والحالة).
* `GET /api/bookings/by-ticket/{ticket_number}` — البحث التام برقم التذكرة لأي مستخدم موثّق (يدعم الوصول لحجوزات الزملاء لتأجيلها/تعديل مسارها مع إخفاء `cost_price` للموظف).
* `GET /api/bookings/` — قائمة الحجوزات مع فلاتر `booking_type`, `status_filter`, `search`.
* `GET /api/bookings/{id}` — تفاصيل حجز محدد.
* `GET /api/bookings/{id}/journal` — جلب قيود اليومية العامة (`JournalEntry`) المرتبطة بالحجز ورصيد العميل.
* `POST /api/bookings/{id}/cancel` — **مغلق (`410 Gone`)**؛ استُبدل بسير عمل طلبات الإلغاء.
* `POST /api/bookings/{id}/cancellation-requests` — رفع طلب إلغاء (`pending_approval`) بدون قيد محاسبي.
* `POST /api/bookings/{id}/cancel-now` — إلغاء فوري واعتماد ذاتي للمدير فقط (`is_self_approved=True`).
* `GET /api/cancellation-requests` و`GET /api/cancellation-requests/{id}` — استعراض طلبات الإلغاء وفق صلاحيات الدور.
* `POST /api/cancellation-requests/{id}/approve` و`reject` و`withdraw` و`disburse` — اعتماد (عكس القيد المحاسبي) أو رفض أو سحب أو صرف الاسترداد عبر الوردية المفتوحة.
* `POST /api/bookings/{id}/postpone` — تأجيل موعد الرحلة وتوثيق السبب في سجل التدقيق.
* `POST /api/bookings/{id}/reroute` — تعديل مسار الرحلة وتوليد قيد تسوية لفارق السعر (`REROUTE`).
* `PATCH /api/bookings/{id}/costing` — إدخال أو تعديل سعر التكلفة والمورد لاحقاً (للمحاسب ومدير النظام فقط، مع قيد `BOOKING_COSTING` أو `COST_ADJUSTMENT` متوازن دون شرط وردية مفتوحة).
* `GET /api/bookings/print-batch` — طباعة دفعة حجوزات في مستند موحد (`ids` بحد أقصى 50، `mode=thermal|a4`, `format=html|pdf`) مع تطبيق صلاحيات الموظف.
* `GET /api/bookings/{id}/print` — طباعة سند الحجز الفردي (`mode=thermal|a4`, `format=html|pdf`).

### 5.3 المالية والورديات والأستاذ العام (`/api/finance`)

* `POST /api/finance/shifts/open` — فتح وردية نقدية متعددة العملات (`SH-XXXX`)، مقيدة بفهرس فريد جزئي `uq_cash_shift_one_open_per_user` لوردية مفتوحة واحدة فقط لكل مستخدم.
* `GET /api/finance/shifts/active` — حالة الوردية النشطة وأرصدتها التفصيلية `balances_by_currency` لعملات `YER`, `SAR`, `USD` شاملة `refunds_out`، و`main_box_funding`، و`expected_cash`، ومؤشر الوردية القديمة (`stale`, `opened_hours`).
* `POST /api/finance/shifts/close` — إغلاق الوردية وحساب `main_box_funding = max(0, -system_balance)` و`expected_cash = max(0, system_balance)` والفارق الفعلي لكل عملة على حدة.
* `GET /api/finance/shifts/history` — سجل الورديات السابقة.
* `GET /api/finance/shifts/{shift_id}/summary` — ملخص الوردية المفتوحة أو المغلقة (حصيلة العملات وعدد الحركات حسب النوع وقائمة الحركات المختصرة) لصاحب الوردية أو المحاسب/المدير فقط.
* `POST /api/finance/receipt-voucher` — سند قبض بسيط.
* `POST /api/finance/receipt-voucher/v2` — سند قبض متعدد التخصيصات (`allocations`) باشتقاق سعر الصرف الحي من الخادم ومنع السداد الزائد وقبول الفائض الدائن.
* `POST /api/finance/payment-voucher` — سند صرف محمي بقفل تشاؤمي وفصل القناة (`1101`/`1102`).
* `POST /api/finance/expense` — تسجيل مصروف تشغيلي (`EX-XXXX`).
* `POST /api/finance/vouchers/{voucher_id}/void` — إلغاء سند مالي (بعد فحص قفل الفترة) وتوليد قيد عكسي مطابق وعكس التخصيصات.
* `GET /api/finance/search` — البحث في السندات المالية بالرقم المرجعي (`RC-` أو `PY-`).
* `GET /api/finance/voucher/{voucher_id}/print` — طباعة السند المالي مع جدول التخصيصات وأرقام التذاكر الحقيقية (`thermal|a4`).
* `GET /api/finance/transactions` — قائمة الحركات المالية.
* `GET /api/finance/ledger/customer/{customer_id}` و`GET /api/finance/ledger/supplier/{supplier_id}` — كشف الحساب التوافقي (`v2`).
* `GET /api/finance/ledger/v3/{entity_type}/{entity_id}` — محرك كشف الحساب المتعدد العملات المعتمد على قيود اليومية (`Ledger v3`).
* `GET /api/finance/ledger/v3/{entity_type}/{entity_id}/export` — تصدير كشف الحساب إلى `excel` أو `pdf`.

### 5.4 العملاء والموردون ولوحة التحكم والتقارير والإعدادات والـ OCR

* **`/api/customers`** (5 مسارات): `GET /search`, `GET /`, `POST /`, `GET /{id}`, `PUT /{id}`.
* **`/api/suppliers`** (4 مسارات): `GET /`, `POST /`, `GET /{id}`, `PUT /{id}`.
* **`/api/dashboard`** (2 مساران): `GET /summary`, `GET /alerts` (تنبيهات المغادرة خلال 48 ساعة مع روابط `https://wa.me/...` مرتبةً أولاً ثم الجوازات ثم المديونيات).
* **`/api/reports`** (3 مسارات): `POST /generate`, `POST /export/excel`, `POST /export/pdf` — تدعم **9 تقارير**: `bookings_detailed`, `revenue`, `expenses`, `profit_loss`, `debts`, `employee_performance`, `cash_flow`, `daily_reconciliation`, `passport_tracking`.
* **`/api/settings`** (18 مساراً): `GET /public`, `GET /office`, `PUT /office`, `POST /logo`, `GET /exchange-rates`, `POST /exchange-rates`, **`GET /exchange-rates/history`**, `GET /users`, `POST /users`, `PUT /users/{id}`, `PATCH /users/{user_id}/status`, `POST /users/{user_id}/reset-password`, `GET /audit-logs` (يدعم فلاتر `action`, `table_name`, `date_from`, `date_to`, `search`), `POST /backup`, `GET /backups`, `GET /backups/{filename}/download`, `GET /period-lock`, `PUT /period-lock`.
* **`/api/ocr`** (2 مساران): `POST /extract-passport`, `POST /extract-id`.

## 6. سجل المراحل الهندسية والعمليات الجراحية المنجزة (`Step 0` إلى `Stage 7-B`)

للتفاصيل الحرفية الكاملة لكل مرحلة وملفاتها المتأثرة وأرقام إيداعاتها يُرجى مراجعة [SURGICAL_STAGES_COMPLETE_RECORD.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/SURGICAL_STAGES_COMPLETE_RECORD.md) وتقرير القبول الحي [LIVE_E2E_ACCEPTANCE_REPORT.md](file:///c:/Users/Mohammed/Desktop/my-system/docs/LIVE_E2E_ACCEPTANCE_REPORT.md):

1. **`Step 0` (`740150c`, `8bdf477`)**: الحوكمة الصارمة، توحيد المرجعية، وتنظيف الجذر.
2. **`Stage 1` (`4bce974`)**: إصلاح أعطال التوافق الـ 10، مسار القاعدة، سبب الإلغاء، طباعة السند، `PassportType`/`PaymentMethod`.
3. **`Stage 2` (`b3cccdc`)**: إحكام المحرك المحاسبي بالقيد المزدوج، أرصدة الموردين، تعدد العملات، واستبعاد السجلات الملغاة.
4. **`Stage 3` (`714e3ce`)**: تشديد RBAC، قيد الـ 24 ساعة للموظف، Smart OCR MRZ Parser، ونوافذ تعديل العملاء والموردين.
5. **`Stage 4 (4-A → 4-D)` (`833e4c1`, `0ce39ad`, `3e53d94`, `a979d34`, `a2d3fe6`)**: فهرس الهاتف والمطابقة الذكية، فصل العملات في التقارير، توقيت المكتب `UTC+3`، قيود الاستحقاق الكاملة والرصيد الدائن `credit_applied`، التحصين الأمني، و`ErrorBoundary`.
6. **`Stage 5-A1 → 5-A5` (`81d3d05` → `ebf90a4`)**: ترحيلات Alembic الرسمية، النسخ الاحتياطي المزدوج، فصل الصندوق `1101` عن البنوك `1102`، الورديات متعددة العملات، قفل الفترة المحاسبية وتقرير `daily_reconciliation`، وتخصيص الدفعات المتعددة من الواجهة.
7. **`Stage 5-B / 5-B2 / 5-B3 / 5-B4` (`8a72e25` → `8819154`)**: ترقية النقل البري والرضع والحجز الجماعي، تعميم الاسم الثلاثي واللقب، فئات ركاب الطيران، اشتقاق سعر الصرف على الخادم وحارس السداد الزائد، الطباعة الحرارية الموحدة `80mm × 60mm` في صفحة واحدة مع الشعار، وطباعة الدفعة ومبيعات اليوم التراكمية.
8. **`Stage 5-C` (`f7de7de`)**: مكتب إصدار الجوازات (`issuing_office`) وتقرير متابعة 24–48 ساعة (`passport_tracking`)، تنبيهات السفر خلال 48 ساعة وروابط واتساب، فلاتر سجل التدقيق، وتشديد تقييد الدخول إلى `10/minute` مع معالج `429` العربي.
9. **الاختبار الحي الشامل والإصلاحات السريعة الأربعة (`7897b0e`, `1695950`, `c7a1e4e`, `466134b`, `9b49c33`)**: اختبار المتصفح الكامل عبر 6 مراحل وإصلاح شعار `Navbar`/بروكسي `/static`/واجهة النسخ الاحتياطي، مزامنة خصم الرصيد الدائن وتكلفة الطيران، عملة وغرامة نافذة الإلغاء، وأولوية فرز التنبيهات.
10. **`Stage 6-A` (`406870d`)**: إزالة الملفات والمكتبات المهملة (`passlib`), دعم `Redis` المرن في `rate_limit.py`, واختبار ASGI حقيقي لإطلاق `429`.
11. **`Stage 6-B` (`1825bf1`)**: إصلاح جمع العملات في بطاقات الملخص المالي بصفحة `/finance` عبر التفصيل لكل عملة والمعادل الحي بالريال اليمني.
12. **`Stage 6-C` (`bcb126c`, `e10c652`)**: إصلاح صياغة الترحيل `0dbfa8a9c1fc` لدعم PostgreSQL، وإضافة اختبار التحقق الشامل على PostgreSQL 16 (`test_stage6_c_postgres.py`) وربطه بوظيفة `postgres-verification` في CI.
13. **`Stage 7-A` (`912bdf3`) (الأمان وسلامة المال)**: فحص ملكية الحجز ومنع التكرار والأقفال في `receipt-voucher/v2`، فحص رصيد الصندوق `1101-*` في الاسترداد وإلغاء السند، منع المستخدمين الافتراضيين في الإنتاج، تهريب HTML في الطباعة والتصدير، الكوكيز الآمنة عبر `COOKIE_SECURE`، والتحقق من أسعار الصرف مع سجل `ExchangeRateHistory` (`b4c5d6e7f8a9`).
14. **`Stage 7-B` (`d272603`, `663d2ab`) (اختبار Docker الآلي + الطباعة الحرارية 210×73 مم)**: إنشاء سكربت فحص الدخان `backend/scripts/docker_smoke.py` وإضافة وظيفة `docker-smoke` في `.github/workflows/ci.yml` (تشغيل Docker Compose وفحص Trivy تحذيري + التحقق من رفض الإقلاع عند غياب `INITIAL_ADMIN_*`)، وترقية الطباعة الحرارية إلى مقاس `210mm × 73mm` مع فاصل `.ticket + .ticket` وتنسيقات `@media screen`/`@media print` ومحاذاة مربع السياسات، وإضافة `GET /api/bookings/print-batch` وتحديث `BookingPrintModal.tsx` لطباعة المستند الموحد في `iframe` واحد، مع إضافة `pypdf` في `backend/requirements-dev.txt` لاختبارات `test_stage7_b.py` في Docker وCI.
15. **`Stage 7-B2` (`42a187f`) (تكبير الخط والشعار + سندات 210×73 مم)**: إعادة تحجيم تذاكر الحجز الحرارية (`210×73` مم، شعار `15.5mm`، قيم `9.5pt` عريض، عنوان `15pt`) وتكبير وضع `A4` (شعار `24.5mm`، قيم `12pt` عريض، عنوان `20pt`) وإزالة `flex` عن `.ticket` لمنع التداخل وملء المساحة الرأسية، وتحديث `generate_financial_voucher_html` لسندات القبض والصرف إلى مقاس `210×73` مم مع دعم تدفق التخصيصات متعددة الصفحات، والتحقق الآلي في `test_stage7_b2.py` والفحص البصري لـ 10 صور.
16. **`Stage 7-C1` (الوردية الإلزامية + منع تعدد الورديات + تمويل الصندوق الرئيسي)**: فرض `require_open_shift` لجميع الأدوار والقنوات عند أي حركة مالية قبل أي كتابة، وتقييد كل مستخدم بوردية مفتوحة واحدة عبر الفهرس الجزئي `uq_cash_shift_one_open_per_user` (ترحيل `c5d6e7f8a9b0`)، واحتساب `main_box_funding` و`refunds_out` و`expected_cash` عند الإغلاق، وإضافة `GET /api/finance/shifts/{shift_id}/summary` و`stale`/`opened_hours` في `shifts/active`، وتحديث الواجهة (`useActiveShift`, `ShiftRequiredBanner`, `ShiftWidget`, ونوافذ السندات والحجوزات).
17. **`Stage 7-C2` (`e61b7e5`) (التعديل بين الموظفين وقاعدة التعديل المالي)**: إضافة `last_modified_by` و`last_modified_at` (ترحيل `d6e7f8a9b0c1`)، وإضافة `GET /api/bookings/by-ticket/{ticket_number}` بمطابقة تامة، وتمكين أي موظف من التأجيل وتغيير المسار غير المالي لأي حجز في أي وقت مع قفل `.with_for_update()` والتدقيق الكامل، وفرض قاعدة التعديل المالي على تغيير المسار (`require_reroute_role`، سبب إلزامي >= 5 أحرف، منع الموظف بعد 24 ساعة من الإنشاء، ومنع سعر بيع سالب) وتحديث `TicketSearchPage.tsx`.
18. **`Stage 7-C2.5` (`b5adcd4`, `aeaadbc`) (مسار التكلفة والمورد + إصلاح قائمة الإجراءات)**: إضافة `PATCH /api/bookings/{id}/costing` للمحاسب والمدير لتحديث التكلفة والمورد بقيود `BOOKING_COSTING`/`COST_ADJUSTMENT` متوازنة دون شرط وردية، وإضافة فلتر `pending_costing` في `/bookings/search`، وإصلاح قصّ قائمة «عمليات إضافية» في `TicketSearchPage.tsx` عبر `createPortal` و`position: fixed` مع نافذة التكلفة والمورد.
19. **`Stage 7-C3` (سير عمل اعتماد الإلغاء والاسترداد والغرامات)**: إنشاء نموذج وترحيل `cancellation_requests` (`e7f8a9b0c1d2`) وخدمة `cancellation_service.py` ومسارات `cancellation_requests.py`، وإغلاق `POST /bookings/{id}/cancel` بـ `410 Gone`، وحذف `check_employee_24h_window`، ومنع تعديل أي حجز عليه طلب مفتوح، وبناء صفحة `CancellationRequestsPage.tsx` وشارة التنقل في `Sidebar.tsx`.

## 7. حالة الإصدار المعتمد للنظام (System Release Status)

* **رقم الإصدار:** `v4.7.1 Auto-Migrate & Cancel-Audit (Post Stage 7-C3.1)`
* **المسارات النشطة:** **81 مساراً برمجياً** عبر 10 موجهات + `/api/health`.
* **جاهزية قواعد البيانات:**
  * **SQLite / Docker Linux:** اجتياز **37/37 اختباراً نشطاً** في `pytest -v` داخل حاوية Docker Linux (`37 passed, 1 skipped` حيث يُتخطى اختبار PostgreSQL تلقائياً عند غياب `DATABASE_URL`).
  * **PostgreSQL 16 (`asyncpg`):** اجتياز كامل وظيفة `postgres-verification` على `postgres:16-alpine` في GitHub Actions.
  * **فحص Docker الإنتاجي (`docker-smoke`):** وظيفة آلية في GitHub Actions للتحقق من مكدس `postgres + redis + backend + frontend (Nginx)` ورفض غياب `INITIAL_ADMIN_*` وفحص Trivy الأمني.
* **الواجهة الأمامية:** مبنية ومختبرة بنجاح عبر `React 18` و`TypeScript` (`tsc --noEmit && vite build`) ومختبرة حياً عبر متصفح Chrome الحقيقي بدون أخطاء في Console أو استجابات `500/404` غير متوقعة.
* **الإجراء اليدوي الوحيد المتبقي قبل الإطلاق الفعلي:** تجربة طباعة التذكرة الحرارية (`210mm × 73mm`) ورقياً على الطابعة الحرارية الفعلية في مكتب العمل مع ضبط هوامش المتصفح على `None` وتفعيل `Background graphics`.
