import json
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog


def _jsonable(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def record(db: Session, user_id: str, entity_type: str, entity_id: str, action: str, changes: dict | None = None) -> None:
    """Adiciona uma linha de histórico à sessão atual (o commit é feito por quem chamou)."""
    payload = None
    if changes:
        payload = json.dumps({k: _jsonable(v) for k, v in changes.items()}, ensure_ascii=False)
    db.add(AuditLog(user_id=user_id, entity_type=entity_type, entity_id=entity_id, action=action, changes=payload))


def list_history(db: Session, user_id: str, entity_id: str | None = None, limit: int = 100) -> list[AuditLog]:
    stmt = select(AuditLog).where(AuditLog.user_id == user_id)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id).limit(limit)
    return list(db.scalars(stmt))
