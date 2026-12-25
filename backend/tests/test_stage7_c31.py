"""
Stage 7-C3.1 Verification Suite (SQLite + static checks + cancellation audit):
1. Empty DB -> creates schema, stamps head; second run is up_to_date.
2. Stamped DB on older revision (c5d6e7f8a9b0) -> upgrades cleanly to head.
3. Unstamped DB with full head schema -> stamps head without changes.
4. Unstamped DB missing last_modified_by/at & cancellation_requests -> baseline c5d6e7f8a9b0, upgrades to head.
5. Unstamped DB missing last_modified_by/at WITH cancellation_requests existing (create_all from newer code) -> succeeds without 'already exists'.
6. Unstamped DB older than b7c8d9e0f1a2 (missing bookings.credit_applied) -> raises Arabic error & leaves DB untouched.
7. Backup failure on PG path (simulated via injected failing backup_fn) -> stops migration without touching DB.
8. ARP_SKIP_AUTO_MIGRATE=1 -> returns skipped without touching DB.
9. Static check: every marker in REVISION_MARKERS appears in its migration file, and TARGET_HEAD_REVISION == ScriptDirectory head.
10. Cancellation audit: approve and cancel-now both log UPDATE audit entry on bookings with action=cancel, request number, and approver.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.middleware.rate_limit import limiter
from app.models.audit_log import AuditLog
from app.models.customer import Customer
from app.models.settings import Settings
from app.models.supplier import Supplier
from app.models.user import User, UserRole
from app.services.counter_service import init_reference_counters
from main import app
from scripts.migrate_on_start import (
    ALEMBIC_INI_PATH,
    REVISION_MARKERS,
    TARGET_HEAD_REVISION,
    get_script_head,
    run_migrations_on_start,
)


def _sqlite_async_url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path.as_posix()}"


def _sqlite_sync_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _create_full_schema(db_path: Path) -> None:
    eng = create_engine(_sqlite_sync_url(db_path))
    try:
        Base.metadata.create_all(eng)
    finally:
        eng.dispose()


def _exec_sql(db_path: Path, statements: list[str]) -> None:
    eng = create_engine(_sqlite_sync_url(db_path))
    try:
        with eng.begin() as conn:
            for s in statements:
                conn.execute(text(s))
    finally:
        eng.dispose()


def _read_db_state(db_path: Path) -> tuple[list[str], set[str], set[str]]:
    eng = create_engine(_sqlite_sync_url(db_path))
    try:
        with eng.connect() as conn:
            insp = inspect(conn)
            tables = set(insp.get_table_names())
            revs: list[str] = []
            if "alembic_version" in tables:
                revs = [r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()]
            booking_cols = {c["name"] for c in insp.get_columns("bookings")} if "bookings" in tables else set()
            return revs, tables, booking_cols
    finally:
        eng.dispose()


def _stamp_revision(db_path: Path, rev: str) -> None:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", _sqlite_async_url(db_path))
    command.stamp(cfg, rev)


def test_1_empty_db_and_repeat_noop(tmp_path: Path):
    db_path = tmp_path / "empty.db"
    url = _sqlite_async_url(db_path)

    res1 = run_migrations_on_start(url, backup=False)
    assert res1["action"] == "initialized_empty"
    assert res1["head"] == TARGET_HEAD_REVISION

    revs, tables, booking_cols = _read_db_state(db_path)
    assert revs == [TARGET_HEAD_REVISION]
    assert "cancellation_requests" in tables
    assert "last_modified_by" in booking_cols

    res2 = run_migrations_on_start(url, backup=False)
    assert res2["action"] == "up_to_date"
    assert res2["head"] == TARGET_HEAD_REVISION


def _drop_last_modified_cols_sqlite(db_path: Path) -> None:
    """حذف عمودَي last_modified_by/at من جدول bookings في SQLite مع إزالة قيد FK المرتبط بهما."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    eng = create_engine(_sqlite_sync_url(db_path))
    try:
        with eng.begin() as conn:
            insp = inspect(conn)
            idx_names = {i["name"] for i in insp.get_indexes("bookings")}
            if "ix_bookings_last_modified_by" in idx_names:
                conn.execute(text("DROP INDEX ix_bookings_last_modified_by"))
            cols = {c["name"] for c in insp.get_columns("bookings")}
            fks = [
                fk for fk in insp.get_foreign_keys("bookings")
                if "last_modified_by" in (fk.get("constrained_columns") or [])
            ]
            # نحذف العمود عبر إعادة بناء الجدول باستخدام batch_alter_table
            mc = MigrationContext.configure(conn)
            op = Operations(mc)
            with op.batch_alter_table("bookings", recreate="always", naming_convention={
                "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            }) as batch_op:
                for fk in fks:
                    name = fk.get("name") or f"fk_bookings_last_modified_by_{fk.get('referred_table', 'users')}"
                    batch_op.drop_constraint(name, type_="foreignkey")
                if "last_modified_at" in cols:
                    batch_op.drop_column("last_modified_at")
                if "last_modified_by" in cols:
                    batch_op.drop_column("last_modified_by")
    finally:
        eng.dispose()


def test_2_stamped_older_revision_upgrades_to_head(tmp_path: Path):
    db_path = tmp_path / "older_stamped.db"
    _create_full_schema(db_path)
    _exec_sql(db_path, ["DROP TABLE IF EXISTS cancellation_requests"])
    _drop_last_modified_cols_sqlite(db_path)
    _stamp_revision(db_path, "c5d6e7f8a9b0")

    res = run_migrations_on_start(_sqlite_async_url(db_path), backup=False)
    assert res["action"] == "upgraded_stamped"
    assert res["baseline"] == "c5d6e7f8a9b0"
    assert res["head"] == TARGET_HEAD_REVISION

    revs, tables, booking_cols = _read_db_state(db_path)
    assert revs == [TARGET_HEAD_REVISION]
    assert "cancellation_requests" in tables
    assert "last_modified_by" in booking_cols and "last_modified_at" in booking_cols


def test_3_unstamped_full_head_schema_stamps_only(tmp_path: Path):
    db_path = tmp_path / "full_unstamped.db"
    _create_full_schema(db_path)

    res = run_migrations_on_start(_sqlite_async_url(db_path), backup=False)
    assert res["action"] == "stamped_head_only"
    assert res["baseline"] == TARGET_HEAD_REVISION
    revs, _, _ = _read_db_state(db_path)
    assert revs == [TARGET_HEAD_REVISION]


def test_4_unstamped_missing_last_modified_and_cancellation_requests(tmp_path: Path):
    db_path = tmp_path / "unstamped_c5.db"
    _create_full_schema(db_path)
    _exec_sql(db_path, ["DROP TABLE IF EXISTS cancellation_requests"])
    _drop_last_modified_cols_sqlite(db_path)

    res = run_migrations_on_start(_sqlite_async_url(db_path), backup=False)
    assert res["action"] == "stamped_and_upgraded"
    assert res["baseline"] == "c5d6e7f8a9b0"
    assert res["head"] == TARGET_HEAD_REVISION

    revs, tables, booking_cols = _read_db_state(db_path)
    assert revs == [TARGET_HEAD_REVISION]
    assert "cancellation_requests" in tables
    assert "last_modified_by" in booking_cols and "last_modified_at" in booking_cols


def test_5_unstamped_missing_cols_with_cancellation_requests_already_existing(tmp_path: Path):
    db_path = tmp_path / "unstamped_partial_create_all.db"
    _create_full_schema(db_path)
    # نحاكي create_all من كود أحدث: جدول cancellation_requests موجود لكن أعمدة last_modified_* ناقصة
    _drop_last_modified_cols_sqlite(db_path)

    res = run_migrations_on_start(_sqlite_async_url(db_path), backup=False)
    assert res["action"] == "stamped_and_upgraded"
    assert res["baseline"] == "c5d6e7f8a9b0"
    assert res["head"] == TARGET_HEAD_REVISION

    revs, tables, booking_cols = _read_db_state(db_path)
    assert revs == [TARGET_HEAD_REVISION]
    assert "cancellation_requests" in tables
    assert "last_modified_by" in booking_cols and "last_modified_at" in booking_cols


def test_6_unstamped_too_old_refuses_startup_and_leaves_db_untouched(tmp_path: Path):
    db_path = tmp_path / "too_old.db"
    _create_full_schema(db_path)
    _exec_sql(db_path, ["ALTER TABLE bookings DROP COLUMN credit_applied"])

    with pytest.raises(RuntimeError, match="b7c8d9e0f1a2"):
        run_migrations_on_start(_sqlite_async_url(db_path), backup=False)

    revs, tables, booking_cols = _read_db_state(db_path)
    assert revs == []
    assert "alembic_version" not in tables
    assert "credit_applied" not in booking_cols


def test_7_pg_backup_failure_aborts_before_migration():
    fake_state = {
        "has_alembic": True,
        "has_app_tables": True,
        "current_revs": ["c5d6e7f8a9b0"],
        "marker_states": {r: True for r, _, _, _ in REVISION_MARKERS},
    }

    async def _fake_inspect(_url: str):
        return fake_state

    def _boom():
        raise IOError("تعذر كتابة النسخة الاحتياطية")

    from contextlib import nullcontext

    with (
        patch("scripts.migrate_on_start._pg_advisory_lock_ctx", return_value=nullcontext()),
        patch("scripts.migrate_on_start._inspect_database_async", side_effect=_fake_inspect),
        patch("scripts.migrate_on_start.command.upgrade") as mock_upgrade,
    ):
        with pytest.raises(RuntimeError, match="النسخة الاحتياطية"):
            run_migrations_on_start("postgresql+asyncpg://u:p@localhost/db", backup=True, backup_fn=_boom)
        mock_upgrade.assert_not_called()


def test_8_skip_auto_migrate_env_flag(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "skipped.db"
    monkeypatch.setenv("ARP_SKIP_AUTO_MIGRATE", "1")
    res = run_migrations_on_start(_sqlite_async_url(db_path), backup=False)
    assert res["action"] == "skipped"
    assert not db_path.exists()


def test_9_static_revision_markers_match_migration_files_and_head():
    assert get_script_head() == TARGET_HEAD_REVISION

    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)

    for rev_id, mtype, target, sub in REVISION_MARKERS:
        rev_obj = script.get_revision(rev_id)
        assert rev_obj is not None, f"Missing revision file for {rev_id}"
        content = Path(rev_obj.path).read_text(encoding="utf-8")
        needle = target if mtype == "table" else sub
        assert needle and needle in content, (
            f"Marker ({mtype}, {target}, {sub}) not found in migration {rev_id} ({rev_obj.path})"
        )


def test_10_cancellation_audit_restored_on_approve_and_cancel_now():
    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with session_factory() as db:
            await init_reference_counters(db)
            admin = User(
                username="admin_aud",
                password_hash=get_password_hash("AdminPass#12345"),
                full_name="المدير",
                role=UserRole.ADMIN,
                is_active=True,
            )
            emp = User(
                username="emp_aud",
                password_hash=get_password_hash("EmpPass#12345"),
                full_name="الموظف",
                role=UserRole.EMPLOYEE,
                is_active=True,
            )
            acc = User(
                username="acc_aud",
                password_hash=get_password_hash("AccPass#12345"),
                full_name="المحاسب",
                role=UserRole.ACCOUNTANT,
                is_active=True,
            )
            cust = Customer(name="عميل تدقيق الإلغاء", phone_number="771234567", id_number="ID-AUD-1")
            supp = Supplier(name="مورد تدقيق الإلغاء", phone_number="779876543")
            office = Settings(office_name="عالم النقل", tagline="اختبار", default_currency="YER")
            db.add_all([admin, emp, acc, cust, supp, office])
            await db.flush()
            cust_id, supp_id = cust.id, supp.id
            await db.commit()

        async def override_get_db():
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        limiter.enabled = False
        transport = ASGITransport(app=app)
        today = date.today()

        def _payload(pp: str):
            return {
                "type": "flight",
                "customer_id": cust_id,
                "supplier_id": supp_id,
                "selling_price": 200,
                "paid_amount": 0,
                "cost_price": 150,
                "currency": "USD",
                "payment_method": "cash",
                "flight_details": {
                    "passenger_name": "مسافر تدقيق",
                    "passenger_phone": "771234567",
                    "passport_number": pp,
                    "birth_date": "1990-01-01",
                    "birth_place": "صنعاء",
                    "airline_company": "اليمنية",
                    "flight_number": "IY-707",
                    "departure_airport": "SAH",
                    "arrival_airport": "RUH",
                    "departure_date": str(today + timedelta(days=2)),
                    "departure_time": "10:00",
                    "ticket_type": "oneway",
                },
            }

        try:
            async with AsyncClient(transport=transport, base_url="http://test") as emp_c, \
                       AsyncClient(transport=transport, base_url="http://test") as acc_c, \
                       AsyncClient(transport=transport, base_url="http://test") as adm_c:
                le = await emp_c.post("/api/auth/login", json={"username": "emp_aud", "password": "EmpPass#12345"})
                la = await acc_c.post("/api/auth/login", json={"username": "acc_aud", "password": "AccPass#12345"})
                ld = await adm_c.post("/api/auth/login", json={"username": "admin_aud", "password": "AdminPass#12345"})
                assert le.status_code == 200 and la.status_code == 200 and ld.status_code == 200
                he = {"X-CSRF-Token": le.json()["csrf_token"]}
                ha = {"X-CSRF-Token": la.json()["csrf_token"]}
                hd = {"X-CSRF-Token": ld.json()["csrf_token"]}

                # Create 2 bookings
                b1 = await emp_c.post("/api/bookings/", json=_payload("PP-AUD-1"), headers=he)
                b2 = await emp_c.post("/api/bookings/", json=_payload("PP-AUD-2"), headers=he)
                assert b1.status_code == 201 and b2.status_code == 201
                b1_id, b2_id = b1.json()["id"], b2.json()["id"]

                # Path 1: request -> approve
                cr1 = await emp_c.post(
                    f"/api/bookings/{b1_id}/cancellation-requests",
                    json={"reason": "اختبار تدقيق الاعتماد", "proposed_refund": 0},
                    headers=he,
                )
                assert cr1.status_code == 201, cr1.text
                cr1_id, cr1_num = cr1.json()["id"], cr1.json()["request_number"]

                app1 = await acc_c.post(
                    f"/api/cancellation-requests/{cr1_id}/approve",
                    json={},
                    headers=ha,
                )
                assert app1.status_code == 200, app1.text

                # Path 2: admin cancel-now
                cn2 = await adm_c.post(
                    f"/api/bookings/{b2_id}/cancel-now",
                    json={"reason": "اختبار تدقيق الإلغاء الفوري", "proposed_refund": 0},
                    headers=hd,
                )
                assert cn2.status_code == 201, cn2.text
                cr2_num = cn2.json()["request_number"]

            # Verify audit logs on bookings table
            async with session_factory() as db:
                rows = (
                    await db.execute(
                        select(AuditLog).where(
                            AuditLog.table_name == "bookings",
                            AuditLog.action == "UPDATE",
                        )
                    )
                ).scalars().all()
                by_record = {r.record_id: r for r in rows}
                assert b1_id in by_record and b2_id in by_record
                d1 = by_record[b1_id].new_data
                d2 = by_record[b2_id].new_data
                assert d1["action"] == "cancel" and d1["cancellation_request"] == cr1_num and d1["approved_by_id"] is not None
                assert d2["action"] == "cancel" and d2["cancellation_request"] == cr2_num and d2["is_self_approved"] is True
        finally:
            app.dependency_overrides.clear()
            limiter.enabled = True
            await engine.dispose()

    asyncio.run(_run())
