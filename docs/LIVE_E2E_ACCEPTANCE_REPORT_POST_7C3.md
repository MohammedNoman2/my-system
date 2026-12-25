# تقرير الاختبار الحي الشامل في المتصفح (ما بعد Stage 7-C3)

- **التاريخ:** `2026-12-25`
- **البيئة:** خادم خلفي `http://127.0.0.1:8000` + واجهة أمامية `http://localhost:5173` (النسخة المحلية المطابقة لـ `dc0242e` بعد إيقاف خادم قديم كان يعمل على المنفذ `8000` بـ 60 مساراً فقط)
- **النسخة الاحتياطية قبل البدء:** `arp_sqlite_backup_20261225_200510.db.gz` (`739,067` بايت، `integrity: ok`، `23` جدولاً)
- **حالة الكود:** لم يُعدّل أي ملف برمجي (Read-Only Code).
- **الحالة النهائية للاختبار:** **متوقف فورياً (FAIL-FAST)** عند **المرحلة 1 — الخطوة 2** بسبب انهيار `ErrorBoundary` في الواجهة الأمامية.

---

## 1. جدول نتائج المراحل والخطوات

| المرحلة / الخطوة | الدور | النتيجة | التفاصيل والملاحظات |
| :--- | :--- | :--- | :--- |
| **النسخ الاحتياطي وتشغيل الخادمين** | — | **ناجح** | تم أخذ النسخة الاحتياطية والتحقق من سلامتها (`23` جدولاً)، وإيقاف عملية قديمة على المنفذ `8000` وتشغيل النسخة الحالية (`HAS_7C3: True`, `HAS_7C25: True`, `PUBLIC_STATUS: 200`, `FRONTEND_STATUS: 200`). |
| **المرحلة 1.1 — تسجيل الدخول (`/login`)** | `admin` | **ناجح** | تسجيل الدخول بـ `admin` / `admin123`، التوجيه التلقائي إلى `/bookings`، `0` أخطاء Console. |
| **المرحلة 1.2أ — بيانات المكتب والشعار (`/settings`)** | `admin` | **ناجح** | عرض بيانات المكتب والشعار (`logo_data` بصيغة base64 PNG) بشكل سليم وواضح في القائمة الجانبية والرأس وبطاقة الهوية. |
| **المرحلة 1.2ب — رفض سعر صرف غير صالح (`rate = 0`)** | `admin` | **فشل حرج (STOP)** | الباك إند رفض الطلب بشكل صحيح بـ `HTTP 422` ورسالة عربية، لكن الواجهة الأمامية مرّرت كائن/مصفوفة `detail` الخام إلى مكوّن `<Toast>` مما أدى لانهيار كامل التطبيق في `ErrorBoundary`. |
| **بقية المرحلة 1 (تحديث سعر صالح، تاريخ الصرف، التدقيق، النسخ الاحتياطي، المستخدمون)** | — | **لم تُنفَّذ** | متوقف تطبيقاً لقاعدة Fail-Fast. |
| **المراحل 2 إلى 7** | — | **لم تُنفَّذ** | متوقف تطبيقاً لقاعدة Fail-Fast. |

---

## 2. تفاصيل التشخيص الحرفي للعائق الحرج

- **المرحلة والخطوة:** المرحلة 1، الخطوة 2 — الإعدادات ← أسعار الصرف ← تجربة إدخال سعر غير صالح (`<= 0`).
- **الرابط:** `http://localhost:5173/settings`
- **الحساب المستخدم:** `admin`
- **المدخلات:** `from_currency: "USD"`, `to_currency: "YER"`, `rate: 0` (الضغط على زر `حفظ السعر`).
- **الطلب والاستجابة (`Network`):**
  - `POST http://localhost:5173/api/settings/exchange-rates` ← **`HTTP 422 Unprocessable Content`**
  - جسم الطلب:
    ```json
    {"from_currency":"USD","to_currency":"YER","rate":0}
    ```
  - جسم الاستجابة:
    ```json
    {"detail":[{"type":"value_error","loc":["body","rate"],"msg":"Value error, سعر الصرف يجب أن يكون أكبر من صفر","input":0,"ctx":{"error":{}}}]}
    ```
- **أخطاء `Console` الحرفية:**
  - `Failed to load resource: the server responded with a status of 422 (Unprocessable Content)`
  - `Uncaught Error: Objects are not valid as a React child (found: object with keys {type, loc, msg, input, ctx}). If you meant to render a collection of children, use an array instead.`
  - موقع الانهيار في الشجرة: `p` ← `div` ← `Toast (src/components/common/Toast.tsx:21:25)` ← `ToastContainer (src/components/common/Toast.tsx:104:18)` ← `ErrorBoundary (src/components/common/ErrorBoundary.tsx:8:5)` ← `App`.
- **الحالة الظاهرة في الواجهة:** شاشة `ErrorBoundary` الكاملة بعبارة: `حدث خطأ غير متوقع في عرض هذه الصفحة`.
- **السبب المرجّح:**
  - الباك إند يعمل بصورة سليمة تماماً ويُعيد خطأ تحقق Pydantic v2 (`detail` عبارة عن مصفوفة كائنات `{type, loc, msg, input, ctx}`).
  - الواجهة الأمامية (مكوّن `Toast.tsx` أو موضع استدعاء `addToast(err.response?.data?.detail, 'error')`) لا تحوّل مصفوفة/كائن `detail` إلى نص عربي قابل للعرض داخل `<p>`، فينهار كامل تطبيق React عند أي خطأ تحقق `422` من FastAPI.

---

## 3. السجلات المرصودة خلال الجلسة

### سجل `Network`
| الطلب | رمز الاستجابة | الملاحظة |
| :--- | :---: | :--- |
| `POST /api/auth/login` | `200` | نجاح دخول `admin` |
| `GET /api/finance/shifts/active` | `200` | لا توجد وردية مفتوحة لـ `admin` |
| `GET /api/settings/office` | `200` | تحميل بيانات المكتب والشعار |
| `GET /api/bookings/?limit=200` | `200` | تحميل صفحة الحجوزات |
| `GET /api/settings/exchange-rates` | `200` | `SAR->YER: 140`, `USD->SAR: 3.75`, `USD->YER: 533` |
| `POST /api/settings/exchange-rates` (`rate: 0`) | `422` | رفض متوقع من الخادم، لكن الواجهة انهارت عند عرضه |

### سجل `Console`
- `0` أخطاء حتى لحظة إرسال `rate: 0`.
- عند إرسال `rate: 0` ظهرت أخطاء `React child object` المذكورة أعلاه وتلتها رسالة `ErrorBoundary`.

---

## 4. الحكم النهائي
- **النظام غير جاهز للانتقال إلى `Stage 7-D` قبل إصلاح هذا العائق.**
- **الإصلاح المقترح (بانتظار موافقتك البرمجية الجراحية):**
  - تطبيع رسائل الخطأ في `frontend/src/components/common/Toast.tsx` (أو دالة مساعدة مركزية لقراءة `err.response?.data?.detail`) بحيث تحوّل مصفوفة/كائن أخطاء FastAPI `422` إلى نص مقروء (استخراج `msg` وحذف بادئة `Value error, `) قبل تمريرها إلى React `<p>`، لمنع انهيار التطبيق عند أي خطأ `422` في كامل النظام.
