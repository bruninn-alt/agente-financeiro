"""Configuração dos testes.

Os testes usam um banco SQLite temporário e NUNCA tocam no seu banco real
(data/agente_financeiro.db). A variável de ambiente precisa ser definida
antes de importar qualquer módulo de "app".
"""
import os
import tempfile
from pathlib import Path

_tmp_dir = tempfile.mkdtemp(prefix="agente_financeiro_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_tmp_dir) / 'test.db').as_posix()}"

import pytest  # noqa: E402

from app.db.init_db import run_migrations  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    run_migrations()
    yield
    engine.dispose()


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
