"""Persist assistant message idempotency across actions and restarts."""

import sqlalchemy as sa
from alembic import op

revision = "0004_assistant_receipts"
down_revision = "0003_pending_actions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "assistant_message_receipts",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("source_message_id", sa.String(160), primary_key=True),
        sa.Column("action_id", sa.String(36), sa.ForeignKey("pending_actions.id", ondelete="CASCADE"), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("assistant_message_receipts")
