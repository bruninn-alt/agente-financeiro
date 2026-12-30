from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db.session import engine
from app.models import Category, MessageEvent, Transaction, User


def _new_user(db, number: str | None = None) -> User:
    user = User(whatsapp_number=number or f"55119{uuid4().int % 10**8:08d}")
    db.add(user)
    db.commit()
    return user


def test_all_tables_exist():
    tables = set(inspect(engine).get_table_names())
    assert {"users", "categories", "transactions", "investments", "audit_logs", "message_events"} <= tables


def test_foreign_keys_are_enforced():
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_create_and_read_transaction(db):
    user = _new_user(db)
    category = Category(user_id=user.id, name="Alimentação", kind="expense")
    db.add(category)
    db.commit()
    tx = Transaction(
        user_id=user.id,
        category_id=category.id,
        kind="expense",
        payment_method="credit",
        description="Mercado",
        amount_cents=15000,
        transaction_date=date(2026, 11, 30),
    )
    db.add(tx)
    db.commit()

    saved = db.get(Transaction, tx.id)
    assert saved.amount_cents == 15000
    assert saved.expense_nature == "eventual"
    assert saved.created_at is not None


def test_duplicate_whatsapp_number_rejected(db):
    user = _new_user(db)
    db.add(User(whatsapp_number=user.whatsapp_number))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_duplicate_message_id_rejected(db):
    """Idempotência: a mesma mensagem do WhatsApp não pode ser processada duas vezes."""
    db.add(MessageEvent(provider_message_id="wamid.TESTE1", whatsapp_number="5511900000000"))
    db.commit()
    db.add(MessageEvent(provider_message_id="wamid.TESTE1", whatsapp_number="5511900000000"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_transaction_requires_existing_user(db):
    db.add(
        Transaction(
            user_id="usuario-inexistente",
            kind="expense",
            description="Fantasma",
            amount_cents=100,
            transaction_date=date(2026, 11, 30),
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_users_data_are_separated(db):
    a, b = _new_user(db), _new_user(db)
    for user, cents in ((a, 1000), (b, 2500)):
        db.add(
            Transaction(
                user_id=user.id,
                kind="expense",
                description="Teste",
                amount_cents=cents,
                transaction_date=date(2026, 11, 1),
            )
        )
    db.commit()
    total_a = db.scalar(select(func.sum(Transaction.amount_cents)).where(Transaction.user_id == a.id))
    total_b = db.scalar(select(func.sum(Transaction.amount_cents)).where(Transaction.user_id == b.id))
    assert (total_a, total_b) == (1000, 2500)


def test_deleting_user_cascades(db):
    user = _new_user(db)
    db.add(Category(user_id=user.id, name="Lazer", kind="expense"))
    db.add(
        Transaction(
            user_id=user.id,
            kind="income",
            description="Salário",
            amount_cents=500000,
            transaction_date=date(2026, 11, 5),
        )
    )
    db.commit()
    user_id = user.id
    db.delete(user)
    db.commit()
    assert db.scalar(select(func.count()).select_from(Transaction).where(Transaction.user_id == user_id)) == 0
    assert db.scalar(select(func.count()).select_from(Category).where(Category.user_id == user_id)) == 0
