import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_api_key
from app.db.session import get_db
from app.models import User
from app.schemas.report import AuditEntry, MonthlySummary
from app.services import audit
from app.services.summary import monthly_summary

router = APIRouter(
    prefix="/users/{user_id}",
    tags=["Resumos e histórico"],
    dependencies=[Depends(require_api_key)],
)


@router.get("/summary", response_model=MonthlySummary)
def summary(
    month: str | None = Query(default=None, description="AAAA-MM (padrão: mês atual)"),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Totais do mês, gastos por forma de pagamento e categoria, e faturas do cartão dos próximos meses."""
    return monthly_summary(db, user.id, month)


@router.get("/history", response_model=list[AuditEntry])
def history(
    entity_id: str | None = Query(default=None, description="Filtra pelo id de um lançamento/investimento"),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user), db: Session = Depends(get_db),
):
    """Histórico de alterações (criações, edições e exclusões)."""
    return [
        AuditEntry(
            id=r.id, entity_type=r.entity_type, entity_id=r.entity_id, action=r.action,
            changes=json.loads(r.changes) if r.changes else None, created_at=r.created_at.isoformat(),
        )
        for r in audit.list_history(db, user.id, entity_id, limit)
    ]
