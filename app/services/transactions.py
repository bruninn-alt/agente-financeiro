from datetime import date, datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.db.session import lock_financial_write
from app.models import Transaction
from app.schemas.transaction import TransactionCreate, TransactionOut, TransactionUpdate
from app.services import audit, categories
from app.services.errors import BusinessRuleError, NotFoundError
from app.utils.dates import add_months, month_bounds, month_label, parse_month, today_local
from app.utils.money import format_brl, split_cents, to_cents


def to_out(tx: Transaction) -> TransactionOut:
    return TransactionOut(
        id=tx.id,
        kind=tx.kind,
        description=tx.description,
        amount_cents=tx.amount_cents,
        amount_brl=format_brl(tx.amount_cents),
        transaction_date=tx.transaction_date,
        purchase_date=tx.purchase_date,
        payment_method=tx.payment_method,
        category=tx.category.name if tx.category else None,
        expense_nature=tx.expense_nature,
        notes=tx.notes,
        card_name=tx.card_name,
        installment_number=tx.installment_number,
        installments_total=tx.installments_total,
        installment_group_id=tx.installment_group_id,
        invoice_month=month_label(tx.invoice_month) if tx.invoice_month else None,
        source_message_id=tx.source_message_id,
        created_at=tx.created_at,
        updated_at=tx.updated_at,
    )


def _active(user_id: str):
    return (Transaction.user_id == user_id, Transaction.deleted_at.is_(None))


def _existing_for_message(db: Session, user_id: str, source_message_id: str) -> list[Transaction]:
    return list(
        db.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(Transaction.user_id == user_id, Transaction.source_message_id == source_message_id)
            .order_by(Transaction.installment_number)
        )
    )


def create_transaction(db: Session, user_id: str, data: TransactionCreate) -> tuple[list[Transaction], bool]:
    """Cria o lançamento (ou as parcelas). Retorna (lançamentos, duplicado?)."""
    try:
        lock_financial_write(db)
        result = stage_transaction(db, user_id, data)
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


def stage_transaction(db: Session, user_id: str, data: TransactionCreate) -> tuple[list[Transaction], bool]:
    """Prepara lançamento e histórico na transação do chamador."""
    if data.source_message_id:
        previous = _existing_for_message(db, user_id, data.source_message_id)
        if previous:
            return previous, True

    purchase_date = data.transaction_date or today_local()
    category = categories.get_or_create(db, user_id, data.category_name, data.kind)
    total_cents = to_cents(data.amount)
    installments = data.installments
    parts = split_cents(total_cents, installments)
    if min(parts) < 1:
        raise BusinessRuleError("O valor é pequeno demais para esse número de parcelas.")

    first_invoice = parse_month(data.invoice_month) if data.invoice_month else purchase_date.replace(day=1)
    group_id = str(uuid4()) if installments > 1 else None
    created: list[Transaction] = []
    for index, cents in enumerate(parts):
        tx = Transaction(
            user_id=user_id,
            category_id=category.id,
            kind=data.kind,
            payment_method=data.payment_method,
            description=data.description,
            amount_cents=cents,
            transaction_date=add_months(purchase_date, index),
            purchase_date=purchase_date,
            expense_nature=data.expense_nature,
            notes=data.notes,
            card_name=data.card_name,
            installments_total=installments,
            installment_number=index + 1,
            installment_group_id=group_id,
            invoice_month=add_months(first_invoice, index) if data.payment_method == "credit" else None,
            source_message_id=data.source_message_id,
        )
        db.add(tx)
        created.append(tx)
    db.flush()
    for tx in created:
        audit.record(
            db, user_id, "transaction", tx.id, "create",
            {"description": tx.description, "amount_cents": tx.amount_cents,
             "kind": tx.kind, "installment": f"{tx.installment_number}/{tx.installments_total}"},
        )
        db.refresh(tx)
    return created, False


def get_transaction(db: Session, user_id: str, transaction_id: str) -> Transaction:
    tx = db.scalar(
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(Transaction.id == transaction_id, *_active(user_id))
    )
    if tx is None:
        raise NotFoundError("Lançamento não encontrado.")
    return tx


def list_transactions(
    db: Session, user_id: str, *, month: str | None = None, kind: str | None = None,
    payment_method: str | None = None, category: str | None = None,
    limit: int = 100, offset: int = 0,
) -> tuple[int, list[Transaction]]:
    conditions = list(_active(user_id))
    if month:
        start, end = month_bounds(parse_month(month))
        conditions += [Transaction.transaction_date >= start, Transaction.transaction_date < end]
    if kind:
        conditions.append(Transaction.kind == kind)
    if payment_method:
        conditions.append(Transaction.payment_method == payment_method)
    if category:
        conditions.append(
            Transaction.category_id.in_(
                select(categories.Category.id).where(
                    categories.Category.user_id == user_id,
                    func.lower(categories.Category.name) == category.lower(),
                )
            )
        )
    total = db.scalar(select(func.count()).select_from(Transaction).where(*conditions)) or 0
    items = list(
        db.scalars(
            select(Transaction)
            .options(joinedload(Transaction.category))
            .where(*conditions)
            .order_by(Transaction.transaction_date.desc(), Transaction.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    )
    return total, items


_REQUIRED_FIELDS = ("description", "amount", "transaction_date", "payment_method", "expense_nature")


def update_transaction(db: Session, user_id: str, transaction_id: str, data: TransactionUpdate) -> Transaction:
    tx = get_transaction(db, user_id, transaction_id)
    sent = data.model_fields_set
    if not sent:
        raise BusinessRuleError("Nenhum campo para alterar foi enviado.")
    for field in _REQUIRED_FIELDS:
        if field in sent and getattr(data, field) is None:
            raise BusinessRuleError(f"O campo '{field}' não pode ficar vazio.")

    changes: dict = {}

    def change(name: str, old, new) -> None:
        if old != new:
            changes[name] = [old, new]

    if "description" in sent:
        new = " ".join(data.description.split())
        change("description", tx.description, new)
        tx.description = new
    if "amount" in sent:
        new = to_cents(data.amount)
        change("amount_cents", tx.amount_cents, new)
        tx.amount_cents = new
    if "transaction_date" in sent:
        change("transaction_date", tx.transaction_date, data.transaction_date)
        tx.transaction_date = data.transaction_date
    if "payment_method" in sent:
        if tx.kind == "income" and data.payment_method == "credit":
            raise BusinessRuleError("Receita não pode ser no cartão de crédito.")
        change("payment_method", tx.payment_method, data.payment_method)
        tx.payment_method = data.payment_method
    if "expense_nature" in sent:
        if tx.kind == "income" and data.expense_nature != "eventual":
            raise BusinessRuleError("expense_nature só se aplica a despesas.")
        change("expense_nature", tx.expense_nature, data.expense_nature)
        tx.expense_nature = data.expense_nature
    if "notes" in sent:
        change("notes", tx.notes, data.notes)
        tx.notes = data.notes
    if "card_name" in sent:
        change("card_name", tx.card_name, data.card_name)
        tx.card_name = data.card_name
    if "invoice_month" in sent:
        new = parse_month(data.invoice_month) if data.invoice_month else None
        change("invoice_month", tx.invoice_month, new)
        tx.invoice_month = new
    if "category_name" in sent:
        category = categories.get_or_create(db, user_id, data.category_name, tx.kind)
        change("category_id", tx.category_id, category.id)
        tx.category_id = category.id

    if tx.payment_method != "credit":
        # Saiu do crédito: limpa os campos que só fazem sentido no cartão
        tx.invoice_month = None
        tx.card_name = None
    elif tx.invoice_month is None:
        tx.invoice_month = (tx.purchase_date or tx.transaction_date).replace(day=1)

    if changes:
        tx.updated_at = datetime.now(timezone.utc)
        audit.record(db, user_id, "transaction", tx.id, "update", changes)
    db.commit()
    db.refresh(tx)
    return tx


def delete_transaction(db: Session, user_id: str, transaction_id: str, all_installments: bool = False) -> int:
    """Exclusão lógica (o registro continua no banco, marcado como excluído). Retorna quantos foram excluídos."""
    tx = get_transaction(db, user_id, transaction_id)
    targets = [tx]
    if all_installments and tx.installment_group_id:
        targets = list(
            db.scalars(
                select(Transaction).where(
                    Transaction.installment_group_id == tx.installment_group_id, *_active(user_id)
                )
            )
        )
    now = datetime.now(timezone.utc)
    for target in targets:
        target.deleted_at = now
        audit.record(
            db, user_id, "transaction", target.id, "delete",
            {"description": target.description, "amount_cents": target.amount_cents},
        )
    db.commit()
    return len(targets)
