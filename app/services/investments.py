from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import lock_financial_write
from app.models import Investment
from app.schemas.investment import InvestmentCreate, InvestmentOut, InvestmentUpdate
from app.services import audit
from app.services.errors import BusinessRuleError, NotFoundError
from app.utils.dates import month_bounds, parse_month, today_local
from app.utils.money import format_brl, to_cents


def to_out(inv: Investment) -> InvestmentOut:
    return InvestmentOut(
        id=inv.id,
        investment_type=inv.investment_type,
        institution=inv.institution,
        description=inv.description,
        amount_cents=inv.amount_cents,
        amount_brl=format_brl(inv.amount_cents),
        investment_date=inv.investment_date,
        yield_note=inv.yield_note,
        current_balance_cents=inv.current_balance_cents,
        current_balance_brl=format_brl(inv.current_balance_cents),
        source_message_id=inv.source_message_id,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
    )


def _active(user_id: str):
    return (Investment.user_id == user_id, Investment.deleted_at.is_(None))


def _existing_for_message(db: Session, user_id: str, source_message_id: str) -> Investment | None:
    return db.scalar(
        select(Investment).where(
            Investment.user_id == user_id, Investment.source_message_id == source_message_id
        )
    )


def create_investment(db: Session, user_id: str, data: InvestmentCreate) -> tuple[Investment, bool]:
    try:
        lock_financial_write(db)
        result = stage_investment(db, user_id, data)
        db.commit()
        return result
    except IntegrityError:
        db.rollback()
        if data.source_message_id:
            previous = _existing_for_message(db, user_id, data.source_message_id)
            if previous:
                return previous, True
        raise
    except Exception:
        db.rollback()
        raise


def stage_investment(db: Session, user_id: str, data: InvestmentCreate) -> tuple[Investment, bool]:
    """Prepara investimento e histórico na transação do chamador."""
    if data.source_message_id:
        previous = _existing_for_message(db, user_id, data.source_message_id)
        if previous:
            return previous, True
    inv = Investment(
        user_id=user_id,
        investment_type=data.investment_type,
        institution=data.institution,
        description=data.description,
        amount_cents=to_cents(data.amount),
        investment_date=data.investment_date or today_local(),
        yield_note=data.yield_note,
        current_balance_cents=to_cents(data.current_balance) if data.current_balance is not None else None,
        source_message_id=data.source_message_id,
    )
    db.add(inv)
    db.flush()
    audit.record(
        db, user_id, "investment", inv.id, "create",
        {"investment_type": inv.investment_type, "amount_cents": inv.amount_cents},
    )
    db.refresh(inv)
    return inv, False


def get_investment(db: Session, user_id: str, investment_id: str) -> Investment:
    inv = db.scalar(select(Investment).where(Investment.id == investment_id, *_active(user_id)))
    if inv is None:
        raise NotFoundError("Investimento não encontrado.")
    return inv


def list_investments(
    db: Session, user_id: str, *, month: str | None = None, year: int | None = None,
    investment_type: str | None = None, limit: int = 100, offset: int = 0,
) -> tuple[int, int, list[Investment]]:
    conditions = list(_active(user_id))
    if month:
        start, end = month_bounds(parse_month(month))
        conditions += [Investment.investment_date >= start, Investment.investment_date < end]
    elif year:
        conditions += [Investment.investment_date >= date(year, 1, 1), Investment.investment_date < date(year + 1, 1, 1)]
    if investment_type:
        conditions.append(func.lower(Investment.investment_type) == investment_type.lower())
    total = db.scalar(select(func.count()).select_from(Investment).where(*conditions)) or 0
    total_cents = db.scalar(select(func.coalesce(func.sum(Investment.amount_cents), 0)).where(*conditions)) or 0
    items = list(
        db.scalars(
            select(Investment).where(*conditions)
            .order_by(Investment.investment_date.desc(), Investment.created_at.desc())
            .limit(limit).offset(offset)
        )
    )
    return total, total_cents, items


def update_investment(db: Session, user_id: str, investment_id: str, data: InvestmentUpdate) -> Investment:
    inv = get_investment(db, user_id, investment_id)
    sent = data.model_fields_set
    if not sent:
        raise BusinessRuleError("Nenhum campo para alterar foi enviado.")
    for field in ("investment_type", "amount", "investment_date"):
        if field in sent and getattr(data, field) is None:
            raise BusinessRuleError(f"O campo '{field}' não pode ficar vazio.")
    changes: dict = {}
    mapping = {
        "investment_type": data.investment_type, "institution": data.institution,
        "description": data.description, "yield_note": data.yield_note,
        "investment_date": data.investment_date,
    }
    for name, new in mapping.items():
        if name in sent and getattr(inv, name) != new:
            changes[name] = [getattr(inv, name), new]
            setattr(inv, name, new)
    if "amount" in sent:
        new = to_cents(data.amount)
        if inv.amount_cents != new:
            changes["amount_cents"] = [inv.amount_cents, new]
            inv.amount_cents = new
    if "current_balance" in sent:
        new = to_cents(data.current_balance) if data.current_balance is not None else None
        if inv.current_balance_cents != new:
            changes["current_balance_cents"] = [inv.current_balance_cents, new]
            inv.current_balance_cents = new
    if changes:
        inv.updated_at = datetime.now(timezone.utc)
        audit.record(db, user_id, "investment", inv.id, "update", changes)
    db.commit()
    db.refresh(inv)
    return inv


def delete_investment(db: Session, user_id: str, investment_id: str) -> None:
    inv = get_investment(db, user_id, investment_id)
    inv.deleted_at = datetime.now(timezone.utc)
    audit.record(
        db, user_id, "investment", inv.id, "delete",
        {"investment_type": inv.investment_type, "amount_cents": inv.amount_cents},
    )
    db.commit()
