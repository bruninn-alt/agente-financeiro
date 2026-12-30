from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.utils.dates import parse_month

TransactionKind = Literal["income", "expense"]
PaymentMethod = Literal["credit", "debit", "pix", "cash", "transfer", "other"]
ExpenseNature = Literal["fixa", "recorrente", "eventual"]

Money = Decimal


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


class TransactionCreate(BaseModel):
    kind: TransactionKind
    description: str = Field(min_length=1, max_length=200)
    # Valor TOTAL da operação em reais. Em compras parceladas, é dividido entre as parcelas.
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    transaction_date: date | None = None  # vazio = hoje
    payment_method: PaymentMethod | None = None
    category_name: str | None = Field(default=None, max_length=80)
    expense_nature: ExpenseNature = "eventual"
    notes: str | None = Field(default=None, max_length=1000)
    # Cartão de crédito
    card_name: str | None = Field(default=None, max_length=60)
    installments: int = Field(default=1, ge=1, le=48)
    invoice_month: str | None = Field(default=None, description="Mês da 1ª fatura, AAAA-MM")
    # Idempotência: id da mensagem do WhatsApp (ou qualquer chave única da operação)
    source_message_id: str | None = Field(default=None, max_length=160)

    @field_validator("description", "category_name", "card_name", mode="before")
    @classmethod
    def _clean(cls, value):
        return _clean_text(value) if isinstance(value, str) else value

    @field_validator("invoice_month")
    @classmethod
    def _check_month(cls, value: str | None) -> str | None:
        if value is not None:
            parse_month(value)
        return value

    @model_validator(mode="after")
    def _check_rules(self):
        if self.kind == "expense" and self.payment_method is None:
            raise ValueError("Informe a forma de pagamento (credit, debit, pix, cash, transfer ou other).")
        if self.kind == "income" and self.payment_method == "credit":
            raise ValueError("Receita não pode ser no cartão de crédito.")
        if self.kind == "income" and self.expense_nature != "eventual":
            raise ValueError("expense_nature só se aplica a despesas.")
        if self.payment_method != "credit" and (
            self.installments > 1 or self.invoice_month or self.card_name
        ):
            raise ValueError("Cartão, parcelas e mês da fatura só valem para pagamento no crédito.")
        return self


class TransactionUpdate(BaseModel):
    """Edição parcial: envie apenas os campos que quer mudar."""

    description: str | None = Field(default=None, min_length=1, max_length=200)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    transaction_date: date | None = None
    payment_method: PaymentMethod | None = None
    category_name: str | None = Field(default=None, max_length=80)
    expense_nature: ExpenseNature | None = None
    notes: str | None = Field(default=None, max_length=1000)
    card_name: str | None = Field(default=None, max_length=60)
    invoice_month: str | None = None

    @field_validator("invoice_month")
    @classmethod
    def _check_month(cls, value: str | None) -> str | None:
        if value is not None:
            parse_month(value)
        return value


class TransactionOut(BaseModel):
    id: str
    kind: str
    description: str
    amount_cents: int
    amount_brl: str
    transaction_date: date
    purchase_date: date | None
    payment_method: str | None
    category: str | None
    expense_nature: str
    notes: str | None
    card_name: str | None
    installment_number: int
    installments_total: int
    installment_group_id: str | None
    invoice_month: str | None
    source_message_id: str | None
    created_at: datetime
    updated_at: datetime | None


class TransactionCreated(BaseModel):
    duplicated: bool = Field(description="True se a mensagem já tinha sido registrada antes (nada novo foi gravado).")
    transactions: list[TransactionOut]


class TransactionList(BaseModel):
    total: int
    items: list[TransactionOut]
