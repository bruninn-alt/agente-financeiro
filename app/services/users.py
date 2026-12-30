from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import lock_financial_write
from app.models import User
from app.schemas.user import UserCreate
from app.services.categories import seed_default_categories
from app.services.errors import NotFoundError


def get_or_create_user(db: Session, data: UserCreate) -> tuple[User, bool]:
    lock_financial_write(db)
    existing = db.scalar(select(User).where(User.whatsapp_number == data.whatsapp_number))
    if existing:
        return existing, False
    user = User(whatsapp_number=data.whatsapp_number, display_name=data.display_name)
    db.add(user)
    db.flush()
    seed_default_categories(db, user.id)
    db.commit()
    return user, True


def get_user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFoundError("Usuário não encontrado.")
    return user


def get_user_by_number(db: Session, number: str) -> User:
    user = db.scalar(select(User).where(User.whatsapp_number == number))
    if user is None:
        raise NotFoundError("Usuário não encontrado.")
    return user
