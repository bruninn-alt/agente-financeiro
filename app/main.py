import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import register_error_handlers
from app.api.routes.health import router as health_router
from app.api.routes.assistant import router as assistant_router
from app.api.routes.investments import router as investments_router
from app.api.routes.reports import router as reports_router
from app.api.routes.transactions import router as transactions_router
from app.api.routes.users import router as users_router
from app.api.routes.whatsapp import router as whatsapp_router
from app.core.config import settings
from app.db.init_db import run_migrations

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Garante que o banco SQLite exista e esteja atualizado ao iniciar a API
    run_migrations()
    logger.info("Banco de dados pronto.")
    yield


app = FastAPI(
    title=settings.app_name,
    description="API do agente financeiro pessoal.",
    version="0.5.4",
    lifespan=lifespan,
)

register_error_handlers(app)
app.include_router(health_router)
app.include_router(users_router)
app.include_router(transactions_router)
app.include_router(investments_router)
app.include_router(reports_router)
app.include_router(assistant_router)
app.include_router(whatsapp_router)


@app.get("/", tags=["Início"])
def home() -> dict[str, str]:
    return {
        "status": "online",
        "message": "Agente Financeiro iniciado.",
        "environment": settings.app_env,
    }
