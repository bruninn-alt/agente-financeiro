"""Persist WhatsApp replies so webhook redelivery can safely retry delivery."""

import sqlalchemy as sa
from alembic import op

revision = "0005_whatsapp_replies"
down_revision = "0004_assistant_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("message_events") as batch:
        batch.add_column(sa.Column("reply_text", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("message_events") as batch:
        batch.drop_column("reply_text")
