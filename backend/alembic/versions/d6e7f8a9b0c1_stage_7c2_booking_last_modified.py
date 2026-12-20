"""Stage 7-C2: Add last_modified_by and last_modified_at to bookings

Revision ID: d6e7f8a9b0c1
Revises: c5d6e7f8a9b0
Create Date: 2026-12-21 01:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d6e7f8a9b0c1"
down_revision: Union[str, None] = "c5d6e7f8a9b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("bookings"):
        return

    existing_cols = {c["name"] for c in inspector.get_columns("bookings")}
    with op.batch_alter_table("bookings", schema=None) as batch_op:
        if "last_modified_by" not in existing_cols:
            batch_op.add_column(sa.Column("last_modified_by", sa.Integer(), nullable=True))
            batch_op.create_foreign_key(
                "fk_bookings_last_modified_by_users",
                "users",
                ["last_modified_by"],
                ["id"],
                ondelete="SET NULL",
            )
        if "last_modified_at" not in existing_cols:
            batch_op.add_column(
                sa.Column("last_modified_at", sa.DateTime(timezone=True), nullable=True)
            )

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("bookings")}
    if "ix_bookings_last_modified_by" not in existing_indexes:
        op.create_index("ix_bookings_last_modified_by", "bookings", ["last_modified_by"], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("bookings"):
        return

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("bookings")}
    if "ix_bookings_last_modified_by" in existing_indexes:
        op.drop_index("ix_bookings_last_modified_by", table_name="bookings")

    existing_cols = {c["name"] for c in inspector.get_columns("bookings")}
    fk_names = [
        fk["name"]
        for fk in inspector.get_foreign_keys("bookings")
        if fk.get("name") and "last_modified_by" in (fk.get("constrained_columns") or [])
    ]
    with op.batch_alter_table("bookings", schema=None) as batch_op:
        for fk_name in fk_names:
            batch_op.drop_constraint(fk_name, type_="foreignkey")
        if "last_modified_at" in existing_cols:
            batch_op.drop_column("last_modified_at")
        if "last_modified_by" in existing_cols:
            batch_op.drop_column("last_modified_by")
