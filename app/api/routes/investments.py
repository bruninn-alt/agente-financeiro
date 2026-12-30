from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_api_key
from app.db.session import get_db
from app.models import User
from app.schemas.investment import (
    InvestmentCreate, InvestmentCreated, InvestmentList, InvestmentOut, InvestmentUpdate,
)
from app.services import investments as service
from app.utils.money import format_brl

router = APIRouter(
    prefix="/users/{user_id}/investments",
    tags=["Investimentos"],
    dependencies=[Depends(require_api_key)],
)


@router.post("", response_model=InvestmentCreated, status_code=status.HTTP_201_CREATED)
def create_investment(
    data: InvestmentCreate, response: Response,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    inv, duplicated = service.create_investment(db, user.id, data)
    if duplicated:
        response.status_code = status.HTTP_200_OK
    return InvestmentCreated(duplicated=duplicated, investment=service.to_out(inv))


@router.get("", response_model=InvestmentList)
def list_investments(
    month: str | None = Query(default=None, description="AAAA-MM"),
    year: int | None = Query(default=None, ge=2000, le=2100),
    investment_type: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    total, total_cents, items = service.list_investments(
        db, user.id, month=month, year=year, investment_type=investment_type, limit=limit, offset=offset,
    )
    return InvestmentList(
        total=total, total_invested_cents=total_cents, total_invested_brl=format_brl(total_cents),
        items=[service.to_out(i) for i in items],
    )


@router.get("/{investment_id}", response_model=InvestmentOut)
def get_investment(investment_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return service.to_out(service.get_investment(db, user.id, investment_id))


@router.patch("/{investment_id}", response_model=InvestmentOut)
def update_investment(
    investment_id: str, data: InvestmentUpdate,
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    return service.to_out(service.update_investment(db, user.id, investment_id, data))


@router.delete("/{investment_id}")
def delete_investment(investment_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    service.delete_investment(db, user.id, investment_id)
    return {"deleted": 1}
