from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator


def _clean_text(value):
    if isinstance(value, str):
        cleaned = " ".join(value.split())
        return cleaned or None
    return value


class InvestmentCreate(BaseModel):
    investment_type: str = Field(min_length=1, max_length=60, description="CDB, Tesouro Direto, Ações, FII...")
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    investment_date: date | None = None  # vazio = hoje
    institution: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=200)
    yield_note: str | None = Field(default=None, max_length=80, description='Rentabilidade, ex.: "105% do CDI"')
    current_balance: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    source_message_id: str | None = Field(default=None, max_length=160)

    @field_validator("investment_type", "institution", "description", "yield_note", mode="before")
    @classmethod
    def _clean(cls, value):
        return _clean_text(value)


class InvestmentUpdate(BaseModel):
    investment_type: str | None = Field(default=None, min_length=1, max_length=60)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    investment_date: date | None = None
    institution: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=200)
    yield_note: str | None = Field(default=None, max_length=80)
    current_balance: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)

    @field_validator("investment_type", "institution", "description", "yield_note", mode="before")
    @classmethod
    def _clean(cls, value):
        return _clean_text(value)


class InvestmentOut(BaseModel):
    id: str
    investment_type: str
    institution: str | None
    description: str | None
    amount_cents: int
    amount_brl: str
    investment_date: date
    yield_note: str | None
    current_balance_cents: int | None
    current_balance_brl: str | None
    source_message_id: str | None
    created_at: datetime
    updated_at: datetime | None


class InvestmentCreated(BaseModel):
    duplicated: bool
    investment: InvestmentOut


class InvestmentList(BaseModel):
    total: int
    total_invested_cents: int
    total_invested_brl: str
    items: list[InvestmentOut]
