"""Stage 7-C1: Enforce unique open cash shift per user via partial unique index

Revision ID: c5d6e7f8a9b0
Revises: b4c5d6e7f8a9
Create Date: 2026-12-11 22:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c5d6e7f8a9b0"
down_revision: Union[str, None] = "b4c5d6e7f8a9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("cash_shifts"):
        return

    dup_rows = conn.execute(
        sa.text(
            "SELECT user_id, COUNT(*) AS cnt "
            "FROM cash_shifts "
            "WHERE status = 'open' "
            "GROUP BY user_id "
            "HAVING COUNT(*) > 1"
        )
    ).fetchall()
    if dup_rows:
        details = ", ".join(f"user_id={r[0]} (count={r[1]})" for r in dup_rows)
        raise RuntimeError(
            f"لا يمكن إنشاء الفهرس الفريد uq_cash_shift_one_open_per_user: "
            f"توجد ورديات مفتوحة مكررة للمستخدمين [{details}]. يجب إغلاق الورديات المكررة يدوياً قبل الترقية."
        )

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("cash_shifts")}
    if "uq_cash_shift_one_open_per_user" not in existing_indexes:
        op.create_index(
            "uq_cash_shift_one_open_per_user",
            "cash_shifts",
            ["user_id"],
            unique=True,
            postgresql_where=sa.text("status = 'open'"),
            sqlite_where=sa.text("status = 'open'"),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("cash_shifts"):
        return
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("cash_shifts")}
    if "uq_cash_shift_one_open_per_user" in existing_indexes:
        op.drop_index("uq_cash_shift_one_open_per_user", table_name="cash_shifts")
