"""Stage 7-A: add exchange_rate_history table

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
Create Date: 2026-12-01 23:20:00.000000
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


revision: str = "b4c5d6e7f8a9"
down_revision: Union[str, None] = "a3b4c5d6e7f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("exchange_rate_history"):
        return

    op.create_table(
        "exchange_rate_history",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("from_currency", sa.String(length=10), nullable=False),
        sa.Column("to_currency", sa.String(length=10), nullable=False),
        sa.Column("old_rate", sa.Numeric(precision=10, scale=4), nullable=True),
        sa.Column("new_rate", sa.Numeric(precision=10, scale=4), nullable=False),
        sa.Column("changed_by", sa.Integer(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_exchange_rate_history_id"), "exchange_rate_history", ["id"], unique=False)
    op.create_index(op.f("ix_exchange_rate_history_from_currency"), "exchange_rate_history", ["from_currency"], unique=False)
    op.create_index(op.f("ix_exchange_rate_history_to_currency"), "exchange_rate_history", ["to_currency"], unique=False)
    op.create_index(op.f("ix_exchange_rate_history_changed_at"), "exchange_rate_history", ["changed_at"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("exchange_rate_history"):
        return

    op.drop_index(op.f("ix_exchange_rate_history_changed_at"), table_name="exchange_rate_history")
    op.drop_index(op.f("ix_exchange_rate_history_to_currency"), table_name="exchange_rate_history")
    op.drop_index(op.f("ix_exchange_rate_history_from_currency"), table_name="exchange_rate_history")
    op.drop_index(op.f("ix_exchange_rate_history_id"), table_name="exchange_rate_history")
    op.drop_table("exchange_rate_history")
