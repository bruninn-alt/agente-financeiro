from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import lock_financial_write
from app.models import Category
from app.services import audit
from app.services.errors import BusinessRuleError, NotFoundError

DEFAULT_EXPENSE_CATEGORIES = [
    "Alimentação", "Moradia", "Contas", "Transporte", "Saúde", "Educação",
    "Lazer", "Compras", "Assinaturas", "Cuidados pessoais", "Outros",
]
DEFAULT_INCOME_CATEGORIES = ["Salário", "Renda extra", "Outras receitas"]
FALLBACK = {"expense": "Outros", "income": "Outras receitas"}


def _valid_name(name: str) -> str:
    normalized = " ".join(name.split())
    if not 1 <= len(normalized) <= 80:
        raise BusinessRuleError("Informe um nome de categoria com 1 a 80 caracteres.")
    return normalized


def seed_default_categories(db: Session, user_id: str) -> None:
    for name in DEFAULT_EXPENSE_CATEGORIES:
        db.add(Category(user_id=user_id, name=name, kind="expense"))
    for name in DEFAULT_INCOME_CATEGORIES:
        db.add(Category(user_id=user_id, name=name, kind="income"))


def _find(db: Session, user_id: str, name: str) -> Category | None:
    return db.scalar(
        select(Category).where(Category.user_id == user_id, func.lower(Category.name) == name.lower())
    )


def get_or_create(db: Session, user_id: str, name: str | None, kind: str) -> Category:
    """Acha a categoria pelo nome (sem diferenciar maiúsculas) ou cria se não existir.

    Isso permite que a IA sugira nomes livres ("Mercado", "Pet") sem quebrar nada.
    """
    wanted = _valid_name(name) if name is not None else FALLBACK[kind]
    category = _find(db, user_id, wanted)
    if category is None:
        category = Category(user_id=user_id, name=wanted, kind=kind)
        db.add(category)
        db.flush()
    return category


def list_categories(db: Session, user_id: str) -> list[Category]:
    return list(db.scalars(select(Category).where(Category.user_id == user_id).order_by(Category.kind, Category.name)))


def create_category(db: Session, user_id: str, name: str, kind: str) -> Category:
    name = _valid_name(name)
    lock_financial_write(db)
    if _find(db, user_id, name):
        raise BusinessRuleError("Já existe uma categoria com esse nome.")
    category = Category(user_id=user_id, name=name, kind=kind)
    db.add(category)
    db.flush()
    audit.record(db, user_id, "category", category.id, "create", {"name": name, "kind": kind})
    db.commit()
    return category


def rename_category(db: Session, user_id: str, category_id: str, new_name: str) -> Category:
    new_name = _valid_name(new_name)
    lock_financial_write(db)
    category = db.scalar(select(Category).where(Category.id == category_id, Category.user_id == user_id))
    if category is None:
        raise NotFoundError("Categoria não encontrada.")
    clash = _find(db, user_id, new_name)
    if clash and clash.id != category.id:
        raise BusinessRuleError("Já existe uma categoria com esse nome.")
    old = category.name
    category.name = new_name
    audit.record(db, user_id, "category", category.id, "update", {"name": [old, new_name]})
    db.commit()
    return category
