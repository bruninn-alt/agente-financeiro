from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_api_key
from app.db.session import get_db
from app.models import User
from app.schemas.transaction import (
    PaymentMethod, TransactionCreate, TransactionCreated, TransactionList, TransactionOut, TransactionUpdate,
)
from app.services import transactions as service

router = APIRouter(
    prefix="/users/{user_id}/transactions",
    tags=["Receitas e despesas"],
    dependencies=[Depends(require_api_key)],
)


@router.post("", response_model=TransactionCreated, status_code=status.HTTP_201_CREATED)
def create_transaction(
    data: TransactionCreate, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Registra uma receita ou despesa.

    - `amount` é o valor TOTAL. Com `installments` > 1 (só crédito), ele é dividido em parcelas.
    - Se `source_message_id` já foi registrado, nada novo é gravado e `duplicated` vem `true` (status 200).
    """
    created, duplicated = service.create_transaction(db, user.id, data)
    if duplicated:
        response.status_code = status.HTTP_200_OK
    return TransactionCreated(duplicated=duplicated, transactions=[service.to_out(t) for t in created])


@router.get("", response_model=TransactionList)
def list_transactions(
    month: str | None = Query(default=None, description="AAAA-MM, ex.: 2026-11"),
    kind: Literal["income", "expense"] | None = None,
    payment_method: PaymentMethod | None = None,
    category: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    total, items = service.list_transactions(
        db, user.id, month=month, kind=kind, payment_method=payment_method,
        category=category, limit=limit, offset=offset,
    )
    return TransactionList(total=total, items=[service.to_out(t) for t in items])


@router.get("/{transaction_id}", response_model=TransactionOut)
def get_transaction(transaction_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return service.to_out(service.get_transaction(db, user.id, transaction_id))


@router.patch("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: str, data: TransactionUpdate,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Edição parcial. Em parcelas, altera somente aquela parcela."""
    return service.to_out(service.update_transaction(db, user.id, transaction_id, data))


@router.delete("/{transaction_id}")
def delete_transaction(
    transaction_id: str,
    all_installments: bool = Query(default=False, description="Exclui todas as parcelas da mesma compra"),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Exclusão lógica: o lançamento some das consultas, mas fica registrado no histórico."""
    deleted = service.delete_transaction(db, user.id, transaction_id, all_installments)
    return {"deleted": deleted}
