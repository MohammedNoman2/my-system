"""Stage 7-C3: Add cancellation_requests table and partial unique index

Revision ID: e7f8a9b0c1d2
Revises: d6e7f8a9b0c1
Create Date: 2026-12-25 15:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e7f8a9b0c1d2"
down_revision: Union[str, None] = "d6e7f8a9b0c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("bookings") or not inspector.has_table("users"):
        return

    if not inspector.has_table("cancellation_requests"):
        op.create_table(
            "cancellation_requests",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("request_number", sa.String(length=50), nullable=False),
            sa.Column("booking_id", sa.Integer(), nullable=False),
            sa.Column("currency", sa.String(length=10), nullable=False),
            sa.Column(
                "status",
                sa.Enum(
                    "pending_approval",
                    "approved_pending_disbursement",
                    "completed",
                    "rejected",
                    "withdrawn",
                    name="cancellationstatus",
                ),
                nullable=False,
            ),
            sa.Column("reason", sa.Text(), nullable=False),
            sa.Column("proposed_refund", sa.Numeric(precision=18, scale=2), nullable=False),
            sa.Column("requested_by", sa.Integer(), nullable=False),
            sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("approved_refund", sa.Numeric(precision=18, scale=2), nullable=True),
            sa.Column("approval_note", sa.Text(), nullable=True),
            sa.Column("approved_by", sa.Integer(), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_self_approved", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("rejection_reason", sa.Text(), nullable=True),
            sa.Column("decided_by", sa.Integer(), nullable=True),
            sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("disbursed_by", sa.Integer(), nullable=True),
            sa.Column("disbursed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("disbursement_transaction_id", sa.Integer(), nullable=True),
            sa.Column("disbursement_shift_id", sa.Integer(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["booking_id"], ["bookings.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
            sa.ForeignKeyConstraint(["approved_by"], ["users.id"]),
            sa.ForeignKeyConstraint(["decided_by"], ["users.id"]),
            sa.ForeignKeyConstraint(["disbursed_by"], ["users.id"]),
            sa.ForeignKeyConstraint(["disbursement_transaction_id"], ["financial_transactions.id"]),
            sa.ForeignKeyConstraint(["disbursement_shift_id"], ["cash_shifts.id"]),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_cancellation_requests_id", "cancellation_requests", ["id"], unique=False)
        op.create_index("ix_cancellation_requests_request_number", "cancellation_requests", ["request_number"], unique=True)
        op.create_index("ix_cancellation_requests_booking_id", "cancellation_requests", ["booking_id"], unique=False)
        op.create_index("ix_cancellation_requests_status", "cancellation_requests", ["status"], unique=False)

    inspector = sa.inspect(conn)
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("cancellation_requests")}
    if "uq_cancellation_one_open_per_booking" not in existing_indexes:
        op.create_index(
            "uq_cancellation_one_open_per_booking",
            "cancellation_requests",
            ["booking_id"],
            unique=True,
            sqlite_where=sa.text("status IN ('pending_approval', 'approved_pending_disbursement')"),
            postgresql_where=sa.text("status IN ('pending_approval', 'approved_pending_disbursement')"),
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if inspector.has_table("cancellation_requests"):
        op.drop_table("cancellation_requests")
    if conn.dialect.name == "postgresql":
        op.execute(sa.text("DROP TYPE IF EXISTS cancellationstatus"))
