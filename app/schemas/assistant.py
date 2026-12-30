from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.transaction import ExpenseNature, PaymentMethod, TransactionKind

AssistantIntentName = Literal[
    "create_transaction",
    "create_investment",
    "query_summary",
    "unknown",
]


class ExtractedAssistantIntent(BaseModel):
    """Formato estruturado esperado do modelo de linguagem. Nunca executa uma ação."""

    model_config = ConfigDict(extra="ignore")

    intent: AssistantIntentName = "unknown"
    confidence: float = Field(default=0.0, ge=0, le=1)
    kind: TransactionKind | None = None
    description: str | None = Field(default=None, max_length=200)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    transaction_date: date | None = None
    payment_method: PaymentMethod | None = None
    category_name: str | None = Field(default=None, max_length=80)
    expense_nature: ExpenseNature = "eventual"
    card_name: str | None = Field(default=None, max_length=60)
    installments: int = Field(default=1, ge=1, le=48)
    invoice_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    investment_type: str | None = Field(default=None, max_length=60)
    investment_date: date | None = None
    institution: str | None = Field(default=None, max_length=80)
    yield_note: str | None = Field(default=None, max_length=80)
    query_scope: Literal[
        "monthly_summary", "category_spending", "payment_spending", "largest_expense", "investments_year"
    ] | None = None
    summary_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    summary_year: int | None = Field(default=None, ge=2000, le=2100)
    summary_category: str | None = Field(default=None, max_length=80)
    summary_payment_method: PaymentMethod | None = None

    @field_validator(
        "description", "category_name", "card_name", "investment_type", "institution",
        "yield_note", "summary_category", mode="before",
    )
    @classmethod
    def clean_text(cls, value):
        if isinstance(value, str):
            value = " ".join(value.split())
            return value or None
        return value


class AssistantMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    source_message_id: str | None = Field(default=None, max_length=160)

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("A mensagem não pode estar vazia.")
        return value


class PendingActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    action_type: str
    status: str
    original_message: str
    payload: dict
    expires_at: datetime
    created_at: datetime


class AssistantMessageResponse(BaseModel):
    status: Literal["answered", "needs_clarification", "awaiting_confirmation", "confirmed", "cancelled", "unknown"]
    reply: str
    intent: str | None = None
    pending_action: PendingActionOut | None = None
    data: dict | None = None


class PendingActionEdit(BaseModel):
    """Campos editáveis da ação pendente. Campos ausentes permanecem inalterados."""

    description: str | None = Field(default=None, min_length=1, max_length=200)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    transaction_date: date | None = None
    payment_method: PaymentMethod | None = None
    category_name: str | None = Field(default=None, max_length=80)
    expense_nature: ExpenseNature | None = None
    card_name: str | None = Field(default=None, max_length=60)
    installments: int | None = Field(default=None, ge=1, le=48)
    invoice_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    investment_type: str | None = Field(default=None, min_length=1, max_length=60)
    investment_date: date | None = None
    institution: str | None = Field(default=None, max_length=80)
    yield_note: str | None = Field(default=None, max_length=80)


class AssistantConfirmRequest(BaseModel):
    confirmation: Literal["confirm", "cancel"]
