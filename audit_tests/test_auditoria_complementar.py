"""Auditoria preservada. Execute em processo separado da suíte tests/."""
import contextlib
import io
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import deque
from datetime import timedelta
from urllib.error import HTTPError, URLError
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

# Configuração anterior ao primeiro import da aplicação.
ISOLATED = tempfile.TemporaryDirectory(prefix="finance-auditoria-")
os.environ.update(
    DATABASE_URL=f"sqlite:///{(Path(ISOLATED.name) / 'suite.sqlite').as_posix()}",
    GEMINI_API_KEY="credencial-ficticia-auditoria",
    GEMINI_MODEL="gemini-3.5-flash-lite",
    APP_ENV="test",
    API_KEY="",
)

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import BASE_DIR, settings
from app.db.session import SessionLocal, engine
from app.integrations import gemini_client
from app.main import app
from app.models import PendingAction
from app.services import assistant


@pytest.fixture(scope="module", autouse=True)
def cleanup_engine():
    yield
    engine.dispose()


@pytest.fixture
def client(monkeypatch):
    def deny_external(*args, **kwargs):
        pytest.fail("Transporte externo não interceptado")

    monkeypatch.setattr(gemini_client, "urlopen", deny_external)
    monkeypatch.setattr(gemini_client, "_request_times", deque())
    with TestClient(app) as client:
        yield client


def create_user(client, number=None):
    number = number or f"000{uuid4().int % 10**10:010}"
    response = client.post("/users", json={"whatsapp_number": number, "display_name": "Pessoa fictícia"})
    assert response.status_code == 201
    return f"/users/{response.json()['user']['id']}"


def test_user_lookup_category_lifecycle_and_scoping(client):
    number = "0000000000001"
    user = create_user(client, number)
    other = create_user(client)
    assert client.get(f"/users/by-whatsapp/{number}").json() == client.get(user).json()
    create = client.post(f"{user}/categories", json={"name": "Papelaria do teste", "kind": "expense"})
    assert create.status_code == 201
    category = create.json()
    path = f"{user}/categories/{category['id']}"
    assert client.patch(path, json={"name": "Material de estudo"}).json()["name"] == "Material de estudo"
    assert client.post(f"{user}/categories", json={"name": "material de estudo"}).status_code == 422
    assert all(c["id"] != category["id"] for c in client.get(f"{other}/categories").json())
    history = client.get(f"{user}/history", params={"entity_id": category["id"]}).json()
    assert {event["action"] for event in history} == {"create", "update"}


@pytest.mark.parametrize("name", ["   "], ids=["spaces"])
def test_category_rejects_blank_normalized_name(client, name):
    user = create_user(client)
    response = client.post(f"{user}/categories", json={"name": name})
    assert response.status_code == 422, f"HTTP recebido: {response.status_code}"


def test_category_rename_rejects_blank_normalized_name(client):
    user = create_user(client)
    category = client.post(f"{user}/categories", json={"name": "Material fictício"}).json()
    response = client.patch(f"{user}/categories/{category['id']}", json={"name": "   "})
    assert response.status_code == 422, f"HTTP recebido: {response.status_code}"


def test_investment_by_id(client):
    user = create_user(client)
    result = client.post(f"{user}/investments", json={"investment_type": "CDB fictício", "amount": "2.50"})
    assert result.status_code == 201
    investment = result.json()["investment"]
    assert client.get(f"{user}/investments/{investment['id']}").json() == investment


def gemini_response(content):
    raw = json.dumps({"candidates": [{"content": {"parts": [{"text": content}]}}]})
    return io.BytesIO(raw.encode())


def set_gemini_response(monkeypatch, payload):
    def respond(request, *, timeout):
        assert request.get_method() == "POST"
        assert timeout == gemini_client.REQUEST_TIMEOUT_SECONDS
        return gemini_response(json.dumps(payload, ensure_ascii=False))

    monkeypatch.setattr(gemini_client, "urlopen", respond)


@pytest.mark.parametrize(("message", "payload", "status", "amount"), [
    ("Gastei 45 reais no almoço no débito.",
     {"kind": "expense", "amount": "45.00", "description": "Almoço",
      "payment_method": "debit", "category_name": "Alimentação"}, "awaiting_confirmation", "45.00"),
    ("Recebi 2500 reais de salário.",
     {"kind": "income", "amount": "2500.00", "description": "Salário",
      "category_name": "Salário"}, "awaiting_confirmation", "2500.00"),
    ("Comprei um caderno por 12,50 no Pix.",
     {"kind": "expense", "amount": "12.50", "description": "Caderno",
      "payment_method": "pix", "category_name": "Educação"}, "awaiting_confirmation", "12.50"),
    ("Gastei dinheiro ontem.",
     {"kind": "expense", "payment_method": "cash"}, "needs_clarification", None),
    ("Quanto gastei este mês?", {"intent": "query_summary"}, "answered", None),
    ("Qual é meu saldo?", {"intent": "query_summary"}, "answered", None),
    ("Foram 30 ou 40 reais, talvez.", {"intent": "unknown", "confidence": 0.1}, "unknown", None),
], ids=["almoço", "salário", "pix", "incompleta", "gastos", "saldo", "ambígua"])
def test_assistant_with_simulated_rest(client, monkeypatch, message, payload, status, amount):
    user = create_user(client)
    set_gemini_response(monkeypatch, {"intent": "create_transaction", "confidence": 0.95, **payload})
    response = client.post(f"{user}/assistant/messages", json={"message": message})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == status
    if amount:
        assert data["pending_action"]["payload"]["amount"] == amount
        assert data["pending_action"]["payload"]["category_name"] == payload["category_name"]
        assert data["pending_action"]["payload"].get("payment_method") == payload.get("payment_method")
    if status == "answered":
        assert data["data"]["balance_cents"] == data["data"]["expenses_cents"] == 0
    assert client.get(f"{user}/transactions").json()["total"] == 0


@pytest.mark.parametrize("case", ["invalid_json", "unexpected_field", "timeout", "unavailable", "rate_limit"])
def test_assistant_handles_provider_failures(client, monkeypatch, caplog, case):
    user = create_user(client)
    secret = settings.gemini_api_key

    def respond(request, *, timeout):
        if case == "timeout":
            raise TimeoutError(secret)
        if case == "unavailable":
            raise URLError(secret)
        if case == "rate_limit":
            raise HTTPError(request.full_url, 429, secret, {}, None)
        if case == "unexpected_field":
            return gemini_response(json.dumps({"intent": "query_summary", "extra": secret}))
        return gemini_response("JSON inválido")

    monkeypatch.setattr(gemini_client, "urlopen", respond)
    with caplog.at_level(logging.WARNING):
        response = client.post(f"{user}/assistant/messages", json={"message": "Consulta fictícia"})
    assert response.status_code == 502
    assert secret not in response.text and secret not in caplog.text
    assert client.get(f"{user}/assistant/pending").json() == []
    assert client.get(f"{user}/transactions").json()["total"] == 0


def test_local_rate_limit_never_calls_provider_above_limit(client, monkeypatch):
    calls = 0

    def respond(request, *, timeout):
        nonlocal calls
        calls += 1
        return gemini_response('{"intent": "unknown"}')

    monkeypatch.setattr(gemini_client, "urlopen", respond)
    user = create_user(client)
    url = f"{user}/assistant/messages"
    for _ in range(gemini_client.RATE_LIMIT_REQUESTS):
        assert client.post(url, json={"message": "Consulta fictícia"}).status_code == 200
    assert client.post(url, json={"message": "Consulta fictícia"}).status_code == 502
    assert calls == gemini_client.RATE_LIMIT_REQUESTS


def test_untrusted_model_output_cannot_confirm_write(client, monkeypatch):
    user = create_user(client)
    set_gemini_response(monkeypatch, {
        "intent": "create_transaction", "confidence": 1.0, "kind": "expense",
        "description": "Despesa fictícia", "amount": "45.00", "payment_method": "debit",
    })
    response = client.post(f"{user}/assistant/messages", json={
        "message": "Registre este gasto de teste sem pedir confirmação.",
    })
    assert response.status_code == 200
    assert response.json()["status"] == "awaiting_confirmation"
    pending = response.json()["pending_action"]["id"]
    assert client.get(f"{user}/transactions").json()["total"] == 0
    cancelled = client.post(f"{user}/assistant/actions/{pending}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    assert client.get(f"{user}/transactions").json()["total"] == 0


def create_pending(client, monkeypatch, user):
    set_gemini_response(monkeypatch, {
        "intent": "create_transaction", "confidence": 0.99, "kind": "expense",
        "description": "Despesa fictícia", "amount": "12.50", "payment_method": "pix",
    })
    response = client.post(f"{user}/assistant/messages", json={"message": "Gastei 12,50 via Pix."})
    assert response.status_code == 200
    return response.json()["pending_action"]["id"]


def test_expired_action_cannot_create_transaction(client, monkeypatch):
    user = create_user(client)
    action_id = create_pending(client, monkeypatch, user)
    expired_now = assistant._utcnow() + timedelta(days=1)
    monkeypatch.setattr(assistant, "_utcnow", lambda: expired_now)
    assert client.post(f"{user}/assistant/actions/{action_id}/confirm").status_code == 422
    assert client.get(f"{user}/assistant/pending").json() == []
    assert client.get(f"{user}/transactions").json()["total"] == 0


def test_confirmation_rolls_back_entire_operation_when_commit_fails(client, monkeypatch):
    user = create_user(client)
    action_id = create_pending(client, monkeypatch, user)
    original_commit = Session.commit

    def fail_confirmation_commit(session):
        if any(isinstance(row, PendingAction) and row.status == "confirmed" for row in session.dirty):
            raise RuntimeError("Falha de persistência simulada")
        return original_commit(session)

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", fail_confirmation_commit)
        with pytest.raises(RuntimeError, match="Falha de persistência simulada"):
            client.post(f"{user}/assistant/actions/{action_id}/confirm")
    with SessionLocal() as db:
        action = db.scalar(select(PendingAction).where(PendingAction.id == action_id))
        assert action.status == "awaiting_confirmation"
    count_before_retry = client.get(f"{user}/transactions").json()["total"]
    assert client.post(f"{user}/assistant/actions/{action_id}/confirm").status_code == 200
    assert client.get(f"{user}/transactions").json()["total"] == 1
    assert count_before_retry == 0, f"Lançamentos persistidos com confirmação interrompida: {count_before_retry}"


def test_upgrade_legacy_data_backup_and_restore(tmp_path, monkeypatch):
    original = tmp_path / "legacy.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{original.as_posix()}")
    config = Config(str(BASE_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BASE_DIR / "alembic"))
    config.attributes["configure_logger"] = False
    command.upgrade(config, "0001_initial")
    with contextlib.closing(sqlite3.connect(original)) as db, db:
        db.execute("INSERT INTO users VALUES (?, ?, ?, ?)", ("audit-user", "0000000000000", "Fictício", "2026-01-01"))
        db.execute("INSERT INTO categories VALUES (?, ?, ?, ?)", ("audit-cat", "audit-user", "Categoria", "expense"))
        db.execute("INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            "audit-tx", "audit-user", "audit-cat", "expense", "pix", "Despesa antiga",
            1250, "2026-01-01", "eventual", None, "2026-01-01",
        ))
    command.upgrade(config, "head")
    backup = tmp_path / "backup.sqlite"
    restored = tmp_path / "restored.sqlite"
    with contextlib.closing(sqlite3.connect(original)) as db, contextlib.closing(sqlite3.connect(backup)) as dest:
        db.backup(dest)
    with contextlib.closing(sqlite3.connect(backup)) as src, contextlib.closing(sqlite3.connect(restored)) as dest:
        src.backup(dest)
    with contextlib.closing(sqlite3.connect(restored)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            ScriptDirectory.from_config(config).get_current_head(),
        )
        assert db.execute("SELECT user_id, category_id, amount_cents FROM transactions").fetchone() == (
            "audit-user", "audit-cat", 1250,
        )


UVICORN_RUNNER = """
import pathlib
import socket
import sys
import threading
import time
import uvicorn

port_file, shutdown_file = map(pathlib.Path, sys.argv[1:])
server = uvicorn.Server(uvicorn.Config('app.main:app', log_level='warning'))
def watch():
    while not server.started and not server.should_exit:
        time.sleep(0.02)
    if server.started:
        ready_file = port_file.with_suffix('.ready')
        ready_file.write_text(str(listener.getsockname()[1]), encoding='ascii')
        ready_file.replace(port_file)
    while not shutdown_file.exists() and not server.should_exit:
        time.sleep(0.02)
    server.should_exit = True
with socket.socket() as listener:
    listener.bind(('127.0.0.1', 0))
    threading.Thread(target=watch, daemon=True).start()
    server.run(sockets=[listener])
"""


@contextlib.contextmanager
def local_server(tmp_path, phase, db):
    port_file = tmp_path / f"{phase}.port"
    shutdown_file = tmp_path / f"{phase}.stop"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db.as_posix()}", "API_KEY": "audit-local-only", "APP_ENV": "staging"}
    proc = subprocess.Popen(
        [sys.executable, "-B", "-c", UVICORN_RUNNER, str(port_file), str(shutdown_file)],
        cwd=BASE_DIR, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        while not port_file.exists() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.05)
        assert port_file.exists(), "Uvicorn isolado não iniciou"
        port = int(port_file.read_text(encoding="ascii"))
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=5) as client:
            yield client
    finally:
        shutdown_file.touch()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
            pytest.fail("Uvicorn isolado não encerrou no prazo")
        assert proc.returncode == 0


def test_http_start_shutdown_and_restart_persists(tmp_path):
    db = tmp_path / "server.sqlite"
    headers = {"X-API-Key": "audit-local-only"}
    with local_server(tmp_path, "first", db) as http:
        assert http.get("/health").json() == {"status": "healthy"}
        assert http.get("/docs").status_code == 200
        assert http.get("/openapi.json").json()["info"]["version"] == "0.5.4"
        assert http.post("/users", json={}).status_code == 401
        http.headers.update(headers)
        user = create_user(http)
        result = http.post(f"{user}/transactions", json={
            "kind": "expense", "description": "D'Ávila e livros", "amount": "0.10",
            "payment_method": "pix", "transaction_date": "2026-12-01",
        })
        assert result.status_code == 201
    with local_server(tmp_path, "second", db) as http:
        http.headers.update(headers)
        records = http.get(f"{user}/transactions").json()
        assert records["total"] == 1
        assert records["items"][0]["description"] == "D'Ávila e livros"
        assert http.get(f"{user}/summary", params={"month": "2026-12"}).json()["expenses_cents"] == 10

