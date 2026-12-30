from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_api_key
from app.db.session import get_db
from app.models import User
from app.schemas.category import CategoryCreate, CategoryOut, CategoryUpdate
from app.schemas.user import UserCreate, UserCreated, UserOut
from app.services import categories as category_service
from app.services import users as user_service

router = APIRouter(tags=["Usuários e categorias"], dependencies=[Depends(require_api_key)])


@router.post("/users", response_model=UserCreated, status_code=status.HTTP_201_CREATED)
def create_user(data: UserCreate, response: Response, db: Session = Depends(get_db)):
    """Cria o usuário (com categorias padrão). Se o número já existir, devolve o existente."""
    user, created = user_service.get_or_create_user(db, data)
    if not created:
        response.status_code = status.HTTP_200_OK
    return UserCreated(created=created, user=UserOut.model_validate(user))


@router.get("/users/by-whatsapp/{whatsapp_number}", response_model=UserOut)
def get_user_by_whatsapp(whatsapp_number: str, db: Session = Depends(get_db)):
    digits = "".join(ch for ch in whatsapp_number if ch.isdigit())
    return user_service.get_user_by_number(db, digits)


@router.get("/users/{user_id}", response_model=UserOut)
def get_user(user: User = Depends(get_current_user)):
    return user


@router.get("/users/{user_id}/categories", response_model=list[CategoryOut])
def list_categories(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return category_service.list_categories(db, user.id)


@router.post("/users/{user_id}/categories", response_model=CategoryOut, status_code=status.HTTP_201_CREATED)
def create_category(data: CategoryCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return category_service.create_category(db, user.id, data.name, data.kind)


@router.patch("/users/{user_id}/categories/{category_id}", response_model=CategoryOut)
def rename_category(
    category_id: str, data: CategoryUpdate,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return category_service.rename_category(db, user.id, category_id, data.name)
