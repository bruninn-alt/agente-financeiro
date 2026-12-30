"""Cria/atualiza o banco aplicando as migrations do Alembic.

Pode ser chamado de três formas (todas equivalentes):
    python -m app.db.init_db
    alembic upgrade head
    automaticamente, ao iniciar a API (veja app/main.py)

É idempotente: se o banco já está atualizado, não faz nada.
"""
import logging

from alembic import command
from alembic.config import Config

from app.core.config import BASE_DIR, settings

logger = logging.getLogger(__name__)


def run_migrations() -> None:
    config = Config(str(BASE_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BASE_DIR / "alembic"))
    # Evita que o Alembic reconfigure o logging da aplicação
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if settings.sqlite_file is not None:
        settings.sqlite_file.parent.mkdir(parents=True, exist_ok=True)
        logger.info("Banco de dados: %s", settings.sqlite_file)
    run_migrations()
    logger.info("Banco de dados pronto.")


if __name__ == "__main__":
    main()
