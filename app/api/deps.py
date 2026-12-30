import secrets

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models import User
from app.services import users as user_service
from app.services.errors import NotFoundError


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Protege a API com a chave do .env (header X-API-Key).

    - Com API_KEY definida: a chave é obrigatória.
    - Sem API_KEY: só é aceito em desenvolvimento. Fora dele, a API se recusa a responder.
    """
    if settings.api_key:
        if not x_api_key or not secrets.compare_digest(x_api_key, settings.api_key):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Chave de API inválida ou ausente.")
        return
    if settings.app_env.lower() not in ("development", "dev", "test"):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "API_KEY não configurada. Defina API_KEY no .env antes de usar fora do desenvolvimento.",
        )


def get_current_user(user_id: str, db: Session = Depends(get_db)) -> User:
    """Resolve o {user_id} da URL. Todas as consultas seguintes filtram por esse usuário."""
    try:
        return user_service.get_user(db, user_id)
    except NotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
