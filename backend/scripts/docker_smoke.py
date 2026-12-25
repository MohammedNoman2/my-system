"""
اختبار الدخان الآلي لحاويات Docker (Stage 7-B):
يتحقق عبر المكتبة القياسية فقط من جاهزية الـ proxy، الواجهة، رفض الدخول الخاطئ،
نجاح دخول المدير الأول مع كوكيز access_token وcsrf_token، والوصول المصادَق عليه ورفض غير المصادَق.
"""
import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request


def _fail(msg: str) -> None:
    print(f"[فشل] {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="فحص دخان حاويات ARP عبر HTTP")
    parser.add_argument("--base-url", required=True, help="الرابط الأساسي مثل http://127.0.0.1")
    parser.add_argument("--admin-user", required=True, help="اسم مستخدم المدير الأول")
    parser.add_argument("--admin-password", required=True, help="كلمة مرور المدير الأول")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")

    # 1. انتظار حتى 150 ثانية حتى يعيد GET {base}/api/health الحالة 200
    print("[1/6] انتظار جاهزية الخادم الخلفي عبر Nginx (GET /api/health)...", flush=True)
    deadline = time.monotonic() + 150.0
    health_ok = False
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{base}/api/health", timeout=5) as resp:
                if resp.status == 200:
                    health_ok = True
                    print("[نجاح 1/6] المسار /api/health أعاد 200 OK عبر الـ proxy.", flush=True)
                    break
                last_err = f"HTTP {resp.status}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(2)
    if not health_ok:
        _fail(f"لم يستجب المسار /api/health بالرمز 200 خلال 150 ثانية: {last_err}")

    # 2. GET {base}/ يعيد 200 ويحوي id="root"
    print("[2/6] فحص واجهة المستخدم الرئيسية (GET /)...", flush=True)
    try:
        with urllib.request.urlopen(f"{base}/", timeout=10) as resp:
            html_body = resp.read().decode("utf-8", errors="replace")
            if resp.status != 200 or 'id="root"' not in html_body:
                _fail(f"صفحة البداية لم تُعد 200 مع id=\"root\" (status={resp.status})")
            print("[نجاح 2/6] الواجهة الرئيسية أعادت 200 OK وتحتوي على id=\"root\".", flush=True)
    except Exception as exc:
        _fail(f"فشل طلب الواجهة الرئيسية: {exc}")

    # 3. تسجيل دخول خاطئ يعيد 401
    print("[3/6] التحقق من رفض بيانات الدخول الخاطئة (401)...", flush=True)
    bad_req = urllib.request.Request(
        f"{base}/api/auth/login",
        data=json.dumps({"username": args.admin_user, "password": f"{args.admin_password}_wrong"}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(bad_req, timeout=10) as resp:
            _fail(f"تسجيل الدخول الخاطئ أعاد {resp.status} بدلاً من 401")
    except urllib.error.HTTPError as err:
        if err.code != 401:
            _fail(f"تسجيل الدخول الخاطئ أعاد {err.code} بدلاً من 401")
        print("[نجاح 3/6] تسجيل الدخول بكلمة مرور خاطئة أعاد 401 Unauthorized.", flush=True)
    except Exception as exc:
        _fail(f"خطأ غير متوقع في اختبار الدخول الخاطئ: {exc}")

    # 4. تسجيل دخول المدير الأول (200) + كوكيز access_token وcsrf_token
    print("[4/6] اختبار تسجيل دخول المدير الأول وضبط الكوكيز...", flush=True)
    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    login_req = urllib.request.Request(
        f"{base}/api/auth/login",
        data=json.dumps({"username": args.admin_user, "password": args.admin_password}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(login_req, timeout=10) as resp:
            if resp.status != 200:
                _fail(f"فشل دخول المدير الأول: status={resp.status}")
            resp.read()
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace")
        _fail(f"فشل دخول المدير الأول: HTTP {err.code} -> {body}")
    except Exception as exc:
        _fail(f"خطأ أثناء دخول المدير الأول: {exc}")

    cookie_names = {c.name for c in cookie_jar}
    if "access_token" not in cookie_names or "csrf_token" not in cookie_names:
        _fail(f"الكوكيز المطلوبة غير مكتملة؛ الكوكيز المستلمة: {sorted(cookie_names)}")
    print(f"[نجاح 4/6] تم تسجيل دخول المدير الأول وضبط الكوكيز: {sorted(cookie_names)}.", flush=True)

    # 5. طلب مصادَق عليه (GET /api/auth/me) يعيد 200 بالكوكيز
    print("[5/6] اختبار الوصول المصادَق عليه (GET /api/auth/me)...", flush=True)
    try:
        with opener.open(f"{base}/api/auth/me", timeout=10) as resp:
            if resp.status != 200:
                _fail(f"المسار المحمي أعاد {resp.status} بدلاً من 200")
            me_data = json.loads(resp.read().decode("utf-8"))
            if me_data.get("username") != args.admin_user:
                _fail(f"اسم المستخدم المرجع لا يطابق المدير الأول: {me_data.get('username')}")
            print("[نجاح 5/6] المسار /api/auth/me أعاد 200 OK للمدير الموثّق.", flush=True)
    except Exception as exc:
        _fail(f"فشل الطلب المصادَق عليه: {exc}")

    # 6. طلب مصادَق عليه بدون كوكيز يعيد 401 أو 403
    print("[6/6] التحقق من رفض الوصول إلى /api/auth/me بدون كوكيز...", flush=True)
    try:
        with urllib.request.urlopen(f"{base}/api/auth/me", timeout=10) as resp:
            _fail(f"الطلب بدون كوكيز أعاد {resp.status} بدلاً من 401/403")
    except urllib.error.HTTPError as err:
        if err.code not in (401, 403):
            _fail(f"الطلب بدون كوكيز أعاد {err.code} بدلاً من 401/403")
        print(f"[نجاح 6/6] رفض الوصول بدون كوكيز بالرمز {err.code}.", flush=True)
    except Exception as exc:
        _fail(f"خطأ غير متوقع عند اختبار رفض الوصول بدون كوكيز: {exc}")

    # 7. التحقق من مطابقة alembic_version في PostgreSQL لرأس المشروع
    print("[7/7] التحقق من مطابقة alembic_version في PostgreSQL لرأس المشروع...", flush=True)
    expected_head = os.getenv("ARP_EXPECTED_ALEMBIC_HEAD", "e7f8a9b0c1d2").strip()
    try:
        pg_user = os.getenv("POSTGRES_USER", "arp_user")
        pg_db = os.getenv("POSTGRES_DB", "arp_db")
        proc = subprocess.run(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "postgres",
                "psql",
                "-U",
                pg_user,
                "-d",
                pg_db,
                "-tAc",
                "SELECT version_num FROM alembic_version;",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            _fail(f"فشل الاستعلام عن alembic_version في PostgreSQL: {proc.stderr.strip()}")
        actual_version = (proc.stdout or "").strip()
        if actual_version != expected_head:
            _fail(
                f"رأس alembic_version في PostgreSQL ({actual_version!r}) لا يطابق الرأس المتوقع ({expected_head!r})."
            )
        print(f"[نجاح 7/7] رأس alembic_version في PostgreSQL مطابق تماماً: {actual_version}.", flush=True)
    except Exception as exc:
        _fail(f"خطأ أثناء التحقق من alembic_version: {exc}")

    print("اكتملت جميع فحوصات docker_smoke بنجاح بنسبة 100%.", flush=True)


if __name__ == "__main__":
    main()
