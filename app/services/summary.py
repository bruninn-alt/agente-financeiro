from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Category, Investment, Transaction
from app.schemas.report import AmountBy, InvoiceTotal, MonthlySummary
from app.utils.dates import month_bounds, month_label, parse_month, today_local
from app.utils.money import format_brl

PAYMENT_LABELS = {
    "credit": "Crédito", "debit": "Débito", "pix": "Pix",
    "cash": "Dinheiro", "transfer": "Transferência", "other": "Outros",
}


def monthly_summary(db: Session, user_id: str, month: str | None = None) -> MonthlySummary:
    """Resumo calculado 100% a partir do banco (nenhum valor é estimado)."""
    first = parse_month(month) if month else today_local().replace(day=1)
    start, end = month_bounds(first)
    base = (
        Transaction.user_id == user_id,
        Transaction.deleted_at.is_(None),
        Transaction.transaction_date >= start,
        Transaction.transaction_date < end,
    )

    def total(kind: str) -> int:
        return db.scalar(
            select(func.coalesce(func.sum(Transaction.amount_cents), 0)).where(*base, Transaction.kind == kind)
        ) or 0

    income, expenses = total("income"), total("expense")
    invested = db.scalar(
        select(func.coalesce(func.sum(Investment.amount_cents), 0)).where(
            Investment.user_id == user_id, Investment.deleted_at.is_(None),
            Investment.investment_date >= start, Investment.investment_date < end,
        )
    ) or 0

    def pct(value: int) -> float | None:
        return round(value * 100 / expenses, 1) if expenses else None

    by_method = [
        AmountBy(name=PAYMENT_LABELS.get(m or "other", m or "Outros"), total_cents=t,
                 total_brl=format_brl(t), percent_of_expenses=pct(t))
        for m, t in db.execute(
            select(Transaction.payment_method, func.sum(Transaction.amount_cents))
            .where(*base, Transaction.kind == "expense")
            .group_by(Transaction.payment_method)
            .order_by(func.sum(Transaction.amount_cents).desc())
        )
    ]
    by_category = [
        AmountBy(name=n or "Sem categoria", total_cents=t, total_brl=format_brl(t), percent_of_expenses=pct(t))
        for n, t in db.execute(
            select(Category.name, func.sum(Transaction.amount_cents))
            .select_from(Transaction)
            .outerjoin(Category, Category.id == Transaction.category_id)
            .where(*base, Transaction.kind == "expense")
            .group_by(Category.name)
            .order_by(func.sum(Transaction.amount_cents).desc())
        )
    ]
    # Faturas do cartão: de este mês em diante (compromissos futuros)
    invoices = [
        InvoiceTotal(invoice_month=month_label(m), total_cents=t, total_brl=format_brl(t))
        for m, t in db.execute(
            select(Transaction.invoice_month, func.sum(Transaction.amount_cents))
            .where(
                Transaction.user_id == user_id, Transaction.deleted_at.is_(None),
                Transaction.kind == "expense", Transaction.payment_method == "credit",
                Transaction.invoice_month >= start,
            )
            .group_by(Transaction.invoice_month)
            .order_by(Transaction.invoice_month)
        )
    ]
    count = db.scalar(select(func.count()).select_from(Transaction).where(*base)) or 0
    balance = income - expenses - invested
    return MonthlySummary(
        month=month_label(first),
        income_cents=income, income_brl=format_brl(income),
        expenses_cents=expenses, expenses_brl=format_brl(expenses),
        invested_cents=invested, invested_brl=format_brl(invested),
        balance_cents=balance, balance_brl=format_brl(balance),
        by_payment_method=by_method, by_category=by_category,
        credit_invoices=invoices, transaction_count=count,
    )
