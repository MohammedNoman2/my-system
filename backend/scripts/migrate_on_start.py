"""
سكربت الترحيل التلقائي الآمن عند إقلاع حاوية الإنتاج (Stage 7-C3.1).
يعمل كخطوة مستقلة قبل تشغيل uvicorn ويخرج بالرمز 0 عند النجاح أو بغيره عند أي فشل.
يدعم PostgreSQL (الإنتاج) وSQLite (الاختبارات) دون تغيير سلوك lifespan.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.database import Base
import app.models  # noqa: F401 — تسجيل جميع النماذج في Base.metadata

ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
TARGET_HEAD_REVISION = "e7f8a9b0c1d2"
MIN_SUPPORTED_REVISION = "b7c8d9e0f1a2"

# معرّف قفل استشاري ثابت على PostgreSQL لمنع تشغيل الترحيلات بالتزامن
PG_ADVISORY_LOCK_ID = 730198451234

# جدول العلامات القاطعة (مرتّب من الأحدث إلى الأقدم) — مستخرجة حرفياً من ملفات الترحيل
# الصيغة: (revision_id, marker_type, target_name, sub_name)
# marker_type: "table" | "column" | "index"
REVISION_MARKERS: tuple[tuple[str, str, str, Optional[str]], ...] = (
    ("e7f8a9b0c1d2", "table", "cancellation_requests", None),
    ("d6e7f8a9b0c1", "column", "bookings", "last_modified_by"),
    ("c5d6e7f8a9b0", "index", "cash_shifts", "uq_cash_shift_one_open_per_user"),
    ("b4c5d6e7f8a9", "table", "exchange_rate_history", None),
    ("a3b4c5d6e7f8", "column", "passport_booking_details", "issuing_office"),
    ("f2a3b4c5d6e7", "column", "flight_booking_details", "passenger_category"),
    ("e1f2a3b4c5d6", "table", "transport_infants", None),
    ("d0e1f2a3b4c5", "column", "settings", "accounting_lock_date"),
    ("c9d0e1f2a3b4", "column", "cash_shifts", "starting_balance_sar"),
    ("b7c8d9e0f1a2", "column", "bookings", "credit_applied"),
)


def _is_postgres(database_url: str) -> bool:
    return database_url.lower().startswith("postgresql")


def _build_alembic_config(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    # ConfigParser يفسّر علامة % كـ interpolation
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def get_script_head() -> str:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    if not head:
        raise RuntimeError("تعذّر تحديد رأس سلسلة Alembic المرجعي.")
    return head


def _marker_exists(inspector, marker_type: str, target_name: str, sub_name: Optional[str]) -> bool:
    if marker_type == "table":
        return inspector.has_table(target_name)
    if marker_type == "column":
        if not inspector.has_table(target_name):
            return False
        cols = {c["name"] for c in inspector.get_columns(target_name)}
        return sub_name in cols
    if marker_type == "index":
        if not inspector.has_table(target_name):
            return False
        indexes = {idx["name"] for idx in inspector.get_indexes(target_name)}
        return sub_name in indexes
    raise ValueError(f"نوع علامة غير معروف: {marker_type}")


def detect_baseline_revision(marker_states: dict[str, bool]) -> Optional[str]:
    """
    يعيد أحدث مراجعة تتحقق علامتها وتتحقق معها علامات جميع المراجعات الأقدم منها
    (بدءاً من b7c8d9e0f1a2). يعيد None إن لم تتحقق علامة b7c8d9e0f1a2 نفسها.
    """
    oldest_first = list(reversed(REVISION_MARKERS))
    baseline: Optional[str] = None
    for rev_id, _, _, _ in oldest_first:
        if not marker_states.get(rev_id, False):
            break
        baseline = rev_id
    return baseline


def _inspect_database_sync(conn) -> dict:
    inspector = inspect(conn)
    tables = set(inspector.get_table_names())
    has_alembic = "alembic_version" in tables
    has_app_tables = ("users" in tables) or ("accounts" in tables)
    current_revs: list[str] = []
    if has_alembic:
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        current_revs = [str(r[0]) for r in rows]

    marker_states: dict[str, bool] = {}
    for rev_id, mtype, target, sub in REVISION_MARKERS:
        marker_states[rev_id] = _marker_exists(inspector, mtype, target, sub)

    return {
        "has_alembic": has_alembic,
        "has_app_tables": has_app_tables,
        "current_revs": current_revs,
        "marker_states": marker_states,
    }


async def _inspect_database_async(database_url: str) -> dict:
    engine = create_async_engine(database_url, echo=False)
    try:
        async with engine.connect() as conn:
            return await conn.run_sync(_inspect_database_sync)
    finally:
        await engine.dispose()


async def _create_all_tables_async(database_url: str) -> None:
    engine = create_async_engine(database_url, echo=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


@contextmanager
def _pg_advisory_lock_ctx(database_url: str):
    """يحجز pg_advisory_lock على اتصال مستقل في خيط مخصص طول مدة الترحيل."""
    if not _is_postgres(database_url):
        yield
        return

    acquired = threading.Event()
    release = threading.Event()
    error_holder: list[BaseException] = []

    def _lock_worker() -> None:
        async def _hold_lock() -> None:
            engine = create_async_engine(database_url, echo=False)
            try:
                async with engine.connect() as conn:
                    await conn.execute(text(f"SELECT pg_advisory_lock({PG_ADVISORY_LOCK_ID})"))
                    await conn.commit()
                    acquired.set()
                    while not release.is_set():
                        await asyncio.sleep(0.05)
                    try:
                        await conn.execute(text(f"SELECT pg_advisory_unlock({PG_ADVISORY_LOCK_ID})"))
                        await conn.commit()
                    except Exception:
                        pass
            finally:
                await engine.dispose()

        try:
            asyncio.run(_hold_lock())
        except BaseException as exc:  # pragma: no cover - يُرفع للخيط الرئيسي
            error_holder.append(exc)
            acquired.set()

    thread = threading.Thread(target=_lock_worker, name="arp-pg-advisory-lock", daemon=True)
    thread.start()
    acquired.wait(timeout=30)
    if error_holder:
        raise RuntimeError(f"فشل حجز القفل الاستشاري على PostgreSQL: {error_holder[0]}") from error_holder[0]
    if not acquired.is_set():
        raise RuntimeError("انتهت مهلة انتظار القفل الاستشاري على PostgreSQL.")

    try:
        yield
    finally:
        release.set()
        thread.join(timeout=15)


def _run_backup_if_needed(database_url: str, backup_enabled: bool, backup_fn: Optional[Callable]) -> None:
    if not backup_enabled or not _is_postgres(database_url):
        return
    print("[ترحيل] جارٍ أخذ نسخة احتياطية إلزامية قبل الترقية على PostgreSQL...", flush=True)
    fn = backup_fn
    if fn is None:
        from app.services.backup_service import create_database_backup
        fn = create_database_backup
    try:
        result = fn()
        print(f"[ترحيل] اكتملت النسخة الاحتياطية بنجاح: {result}", flush=True)
    except Exception as exc:
        raise RuntimeError(
            f"فشل أخذ النسخة الاحتياطية قبل الترحيل؛ تم إيقاف الترقية حفاظاً على البيانات: {exc}"
        ) from exc


def run_migrations_on_start(
    database_url: Optional[str] = None,
    *,
    backup: bool = True,
    backup_fn: Optional[Callable] = None,
) -> dict:
    """
    ينفّذ منطق الترحيل التلقائي الآمن على قاعدة البيانات المحددة:
    1) قاعدة فارغة: create_all ثم alembic stamp head.
    2) قاعدة فيها alembic_version: إن اختلفت عن الرأس -> نسخة احتياطية (PG) ثم upgrade head.
    3) قاعدة قديمة غير مختومة: كشف خط الأساس عبر REVISION_MARKERS -> نسخة احتياطية (PG) -> stamp -> upgrade head.
    """
    if os.getenv("ARP_SKIP_AUTO_MIGRATE", "").strip() == "1":
        print("[ترحيل] تم تخطي الترحيل التلقائي بسبب ضبط ARP_SKIP_AUTO_MIGRATE=1.", flush=True)
        return {"action": "skipped", "baseline": None, "head": None}

    db_url = database_url or settings.DATABASE_URL
    script_head = get_script_head()
    if script_head != TARGET_HEAD_REVISION:
        raise RuntimeError(
            f"تعارض في رأس Alembic المرجعي: السكربت يتوقع '{TARGET_HEAD_REVISION}' لكن المجلد يشير إلى '{script_head}'."
        )

    alembic_cfg = _build_alembic_config(db_url)

    with _pg_advisory_lock_ctx(db_url):
        state = asyncio.run(_inspect_database_async(db_url))
        has_alembic = state["has_alembic"]
        has_app_tables = state["has_app_tables"]
        current_revs = state["current_revs"]
        marker_states = state["marker_states"]

        action = "noop"
        baseline: Optional[str] = None

        if not has_alembic and not has_app_tables:
            # الحالة 1: قاعدة بيانات فارغة تماماً
            print("[ترحيل] قاعدة بيانات فارغة؛ جارٍ إنشاء الجداول عبر Base.metadata.create_all وختم الرأس...", flush=True)
            asyncio.run(_create_all_tables_async(db_url))
            command.stamp(alembic_cfg, "head")
            action = "initialized_empty"
            baseline = script_head
        elif has_alembic:
            # الحالة 2: قاعدة بيانات مختومة مسبقاً
            if current_revs == [script_head]:
                print(f"[ترحيل] قاعدة البيانات على أحدث مراجعة بالفعل ({script_head})؛ لا يلزم أي ترحيل.", flush=True)
                action = "up_to_date"
                baseline = script_head
            else:
                baseline = current_revs[0] if current_revs else None
                print(f"[ترحيل] ترقية قاعدة مختومة من المراجعة {current_revs} إلى {script_head}...", flush=True)
                _run_backup_if_needed(db_url, backup, backup_fn)
                command.upgrade(alembic_cfg, "head")
                action = "upgraded_stamped"
        else:
            # الحالة 3: قاعدة بيانات قديمة غير مختومة (جداول تطبيق بدون alembic_version)
            baseline = detect_baseline_revision(marker_states)
            if baseline is None:
                raise RuntimeError(
                    f"مخطط قاعدة البيانات قديم جداً ولا يحقق علامة خط الأساس الأدنى ({MIN_SUPPORTED_REVISION}: عمود bookings.credit_applied). "
                    "تم رفض الإقلاع دون أي تعديل؛ يلزم التدخل اليدوي للترقية."
                )
            print(f"[ترحيل] قاعدة غير مختومة؛ خط الأساس المكتشف: {baseline}، الرأس المستهدف: {script_head}.", flush=True)
            if baseline == script_head:
                command.stamp(alembic_cfg, script_head)
                action = "stamped_head_only"
            else:
                _run_backup_if_needed(db_url, backup, backup_fn)
                command.stamp(alembic_cfg, baseline)
                command.upgrade(alembic_cfg, "head")
                action = "stamped_and_upgraded"

        # التحقق النهائي الإلزامي من وصول القاعدة إلى الرأس المطلوب
        final_state = asyncio.run(_inspect_database_async(db_url))
        final_revs = final_state["current_revs"]
        if final_revs != [script_head]:
            raise RuntimeError(
                f"فشل التحقق بعد الترحيل: المراجعة الحالية {final_revs} لا تطابق الرأس المطلوب '{script_head}'."
            )

        print(f"[ترحيل] تم التحقق النهائي بنجاح: الإجراء={action}، خط الأساس={baseline}، الرأس={script_head}.", flush=True)
        return {"action": action, "baseline": baseline, "head": script_head}


def main() -> int:
    try:
        run_migrations_on_start()
        return 0
    except Exception as exc:
        print(f"[خطأ ترحيل حرج] {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
