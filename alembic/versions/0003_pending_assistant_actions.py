"""Persisted assistant actions awaiting details or explicit confirmation.

Revision ID: 0003_pending_actions
Revises: 0002_financial_core
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_pending_actions"
down_revision = "0002_financial_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pending_actions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_type", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("original_message", sa.Text(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("origin_message_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('awaiting_details', 'awaiting_confirmation', 'confirmed', 'cancelled', 'expired')",
            name="ck_pending_actions_status",
        ),
    )
    op.create_index("ix_pending_actions_user_id", "pending_actions", ["user_id"])
    op.create_index("ix_pending_actions_user_status", "pending_actions", ["user_id", "status"])
    op.create_index(
        "uq_pending_actions_user_origin_message",
        "pending_actions",
        ["user_id", "origin_message_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_pending_actions_user_origin_message", table_name="pending_actions")
    op.drop_index("ix_pending_actions_user_status", table_name="pending_actions")
    op.drop_index("ix_pending_actions_user_id", table_name="pending_actions")
    op.drop_table("pending_actions")
