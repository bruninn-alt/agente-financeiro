from pydantic import BaseModel


class AmountBy(BaseModel):
    name: str
    total_cents: int
    total_brl: str
    percent_of_expenses: float | None = None


class InvoiceTotal(BaseModel):
    invoice_month: str
    total_cents: int
    total_brl: str


class MonthlySummary(BaseModel):
    month: str
    income_cents: int
    income_brl: str
    expenses_cents: int
    expenses_brl: str
    invested_cents: int
    invested_brl: str
    balance_cents: int  # receitas - despesas - investimentos
    balance_brl: str
    by_payment_method: list[AmountBy]
    by_category: list[AmountBy]
    credit_invoices: list[InvoiceTotal]
    transaction_count: int


class AuditEntry(BaseModel):
    id: str
    entity_type: str
    entity_id: str
    action: str
    changes: dict | None
    created_at: str
