from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Transaction(Base):
    """Receitas e despesas. Investimentos ficam em uma tabela própria (investments)."""

    __tablename__ = "transactions"
    __table_args__ = (
        # Idempotência: a mesma mensagem do WhatsApp não gera o mesmo lançamento duas vezes.
        # (NULL é permitido várias vezes: lançamentos feitos fora do WhatsApp não têm mensagem.)
        Index(
            "uq_transactions_user_source_installment",
            "user_id",
            "source_message_id",
            "installment_number",
            unique=True,
        ),
        Index("ix_transactions_invoice_month", "invoice_month"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[str | None] = mapped_column(
        ForeignKey("categories.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(20), index=True)  # income, expense
    payment_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    description: Mapped[str] = mapped_column(String(200))
    amount_cents: Mapped[int] = mapped_column(Integer)
    # Data em que o valor "pesa" no orçamento. Na parcela 2 de uma compra no crédito,
    # é a data da parcela; a data original da compra fica em purchase_date.
    transaction_date: Mapped[date] = mapped_column(Date, index=True)
    expense_nature: Mapped[str] = mapped_column(String(20), default="eventual")  # fixa, recorrente, eventual
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    # --- Etapa 4 ---
    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    card_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    installments_total: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    installment_number: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    installment_group_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    invoice_month: Mapped[date | None] = mapped_column(Date, nullable=True)  # dia 1 do mês da fatura
    source_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=lambda: datetime.now(timezone.utc)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="transactions")
    category = relationship("Category")
