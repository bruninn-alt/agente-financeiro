from fastapi import APIRouter
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import engine

router = APIRouter(prefix="/health", tags=["Saúde"])

EXPECTED_TABLES = {
    "users", "categories", "transactions", "investments", "audit_logs", "message_events",
    "pending_actions", "assistant_message_receipts",
}


@router.get("")
def health() -> dict[str, str]:
    return {"status": "healthy"}


@router.get("/database")
def database_health() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        missing = EXPECTED_TABLES - set(inspect(engine).get_table_names())
        if missing:
            return {
                "status": "error",
                "database": "tables_missing",
                "missing": ", ".join(sorted(missing)),
            }
        return {"status": "connected", "database": "available", "engine": engine.dialect.name}
    except SQLAlchemyError:
        return {"status": "error", "database": "unavailable"}
