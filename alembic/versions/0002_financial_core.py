"""Etapa 4: cadastro financeiro (parcelas, faturas, investimentos e histórico).

Revision ID: 0002_financial_core
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_financial_core"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("transactions") as batch:
        batch.add_column(sa.Column("purchase_date", sa.Date(), nullable=True))
        batch.add_column(sa.Column("card_name", sa.String(length=60), nullable=True))
        batch.add_column(sa.Column("installments_total", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("installment_number", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("installment_group_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("invoice_month", sa.Date(), nullable=True))
        batch.add_column(sa.Column("source_message_id", sa.String(length=160), nullable=True))
        batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_transactions_installment_group_id", "transactions", ["installment_group_id"])
    op.create_index("ix_transactions_invoice_month", "transactions", ["invoice_month"])
    op.create_index(
        "uq_transactions_user_source_installment",
        "transactions",
        ["user_id", "source_message_id", "installment_number"],
        unique=True,
    )

    op.create_table(
        "investments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("investment_type", sa.String(length=60), nullable=False),
        sa.Column("institution", sa.String(length=80), nullable=True),
        sa.Column("description", sa.String(length=200), nullable=True),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("investment_date", sa.Date(), nullable=False),
        sa.Column("yield_note", sa.String(length=80), nullable=True),
        sa.Column("current_balance_cents", sa.Integer(), nullable=True),
        sa.Column("source_message_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_investments_user_id", "investments", ["user_id"])
    op.create_index("ix_investments_investment_date", "investments", ["investment_date"])
    op.create_index("uq_investments_user_source", "investments", ["user_id", "source_message_id"], unique=True)

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_type", sa.String(length=30), nullable=False),
        sa.Column("entity_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("changes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.create_index("ix_audit_logs_entity_id", "audit_logs", ["entity_id"])


def downgrade() -> None:
    op.drop_index("ix_audit_logs_entity_id", table_name="audit_logs")
    op.drop_index("ix_audit_logs_user_id", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("uq_investments_user_source", table_name="investments")
    op.drop_index("ix_investments_investment_date", table_name="investments")
    op.drop_index("ix_investments_user_id", table_name="investments")
    op.drop_table("investments")

    op.drop_index("uq_transactions_user_source_installment", table_name="transactions")
    op.drop_index("ix_transactions_invoice_month", table_name="transactions")
    op.drop_index("ix_transactions_installment_group_id", table_name="transactions")
    with op.batch_alter_table("transactions") as batch:
        for column in (
            "deleted_at", "updated_at", "source_message_id", "invoice_month",
            "installment_group_id", "installment_number", "installments_total",
            "card_name", "purchase_date",
        ):
            batch.drop_column(column)
