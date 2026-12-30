from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

_connect_args: dict = {}

if settings.is_sqlite:
    # Cria a pasta do arquivo .db se ela ainda não existir
    if settings.sqlite_file is not None:
        settings.sqlite_file.parent.mkdir(parents=True, exist_ok=True)
    # O FastAPI atende requisições em threads diferentes
    _connect_args["check_same_thread"] = False

engine: Engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    connect_args=_connect_args,
)

if settings.is_sqlite:

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        # SQLite NÃO aplica chaves estrangeiras por padrão: sem isso, o
        # isolamento entre usuários e o ON DELETE CASCADE não funcionariam.
        cursor.execute("PRAGMA foreign_keys=ON")
        # WAL: leituras não bloqueiam escritas e há menos risco de corrupção
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def lock_financial_write(db: Session) -> None:
    """Reserva a escrita SQLite antes de ler o estado que será alterado."""
    connection = db.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def get_db() -> Generator[Session, None, None]:
    """Dependência do FastAPI: uma sessão por requisição, sempre fechada no final.

    Uso:  def rota(db: Session = Depends(get_db)): ...
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
