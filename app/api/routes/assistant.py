from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_api_key
from app.db.session import get_db
from app.models import User
from app.schemas.assistant import (
    AssistantMessageRequest,
    AssistantMessageResponse,
    PendingActionEdit,
    PendingActionOut,
)
from app.services import assistant as assistant_service

router = APIRouter(
    prefix="/users/{user_id}/assistant",
    tags=["Assistente com IA"],
    dependencies=[Depends(require_api_key)],
)


@router.post("/messages", response_model=AssistantMessageResponse)
def send_message(
    data: AssistantMessageRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Interpreta uma mensagem, responde consultas ou prepara uma ação para confirmação.

    Esta rota ainda é uma interface de integração protegida por API_KEY. O webhook
    oficial da Meta e a autenticação do remetente serão adicionados na integração WhatsApp.
    """
    return assistant_service.process_message(
        db, user.id, data.message, source_message_id=data.source_message_id
    )


@router.get("/pending", response_model=list[PendingActionOut])
def get_pending(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Lista ações do usuário aguardando detalhes ou confirmação."""
    return assistant_service.list_pending_actions(db, user.id)


@router.post("/actions/{action_id}/confirm", response_model=AssistantMessageResponse)
def confirm_action(
    action_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Confirma e registra uma despesa, receita ou investimento pendente."""
    return assistant_service.confirm_pending(db, user.id, action_id)


@router.post("/actions/{action_id}/cancel", response_model=AssistantMessageResponse)
def cancel_action(
    action_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cancela a ação pendente sem criar movimentação."""
    return assistant_service.cancel_pending(db, user.id, action_id)


@router.patch("/actions/{action_id}", response_model=PendingActionOut)
def edit_action(
    action_id: str,
    data: PendingActionEdit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Edita os campos de uma ação antes da confirmação."""
    return assistant_service.edit_pending_action(db, user.id, action_id, data)
