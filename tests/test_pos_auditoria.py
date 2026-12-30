"""Regressões da correção pós-auditoria. O provedor é simulado em todos os testes."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from io import BytesIO
import json
import logging
import os
import sqlite3
import subprocess
import sys
from threading import Barrier
from urllib.error import HTTPError
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.core.config import BASE_DIR, Settings, settings
from app.db.session import SessionLocal
from app.integrations import gemini_client
from app.main import app
from app.models import PendingAction
from app.schemas.assistant import ExtractedAssistantIntent
from app.services import assistant, categories
from app.services.errors import AIConfigurationError, AIProviderError, BusinessRuleError


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(settings, "api_key", "")
    monkeypatch.setattr(settings, "app_env", "test")
    with TestClient(app) as client:
        yield client


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "credencial-ficticia-053")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(settings, "gemini_max_attempts", 3)
    monkeypatch.setattr(settings, "gemini_requests_per_minute", 10)
    monkeypatch.setattr(gemini_client, "_request_times", deque())
    monkeypatch.setattr(gemini_client, "_retry_not_before", {})
    monkeypatch.setattr(gemini_client.random, "uniform", lambda a, b: 0.125)
    return gemini_client


def user_path(api):
    created = api.post("/users", json={"whatsapp_number": f"000{uuid4().int % 10**11:011}"})
    assert created.status_code == 201
    return f"/users/{created.json()['user']['id']}"


def make_pending(api, monkeypatch, user, kind="transaction", origin="origin"):
    intent = (
        ExtractedAssistantIntent(intent="create_investment", confidence=0.99, amount=Decimal("12.50"),
                                 investment_type="CDB fictício")
        if kind == "investment" else
        ExtractedAssistantIntent(intent="create_transaction", confidence=0.99, kind="expense",
                                 amount=Decimal("12.50"), description="Despesa fictícia",
                                 payment_method="pix", category_name="Categoria exclusiva")
    )
    monkeypatch.setattr(assistant, "extract_intent", lambda *args, **kwargs: intent)
    response = api.post(f"{user}/assistant/messages", json={"message": "Mensagem fictícia", "source_message_id": origin})
    assert response.status_code == 200
    assert response.json()["status"] == "awaiting_confirmation"
    return response.json()["pending_action"]["id"]


def race(*jobs):
    barrier = Barrier(len(jobs))

    def run(job):
        barrier.wait(timeout=5)
        return job()

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(run, job) for job in jobs]
        return [future.result(timeout=15) for future in futures]


@pytest.mark.parametrize("kind", ["transaction", "investment"])
def test_simultaneous_confirmations_make_one_record(api, monkeypatch, kind):
    user = user_path(api)
    pending_id = make_pending(api, monkeypatch, user, kind)
    url = f"{user}/assistant/actions/{pending_id}/confirm"
    first, second = race(lambda: api.post(url), lambda: api.post(url))
    assert first.status_code == second.status_code == 200
    assert [r.json()["status"] for r in (first, second)] == ["confirmed", "confirmed"]
    assert sum(r.json()["data"] is not None for r in (first, second)) == 1
    assert api.get(f"{user}/{kind}s").json()["total"] == 1
    assert api.get(f"{user}/assistant/pending").json() == []


def test_concurrent_cancel_and_confirm_have_one_terminal_result(api, monkeypatch):
    user = user_path(api)
    pending_id = make_pending(api, monkeypatch, user)
    url = f"{user}/assistant/actions/{pending_id}"
    confirm, cancel = race(lambda: api.post(f"{url}/confirm"), lambda: api.post(f"{url}/cancel"))
    assert sorted([confirm.status_code, cancel.status_code]) == [200, 422]
    expected = int(confirm.status_code == 200)
    assert api.get(f"{user}/transactions").json()["total"] == expected
    assert api.get(f"{user}/assistant/pending").json() == []


def test_simultaneous_duplicate_messages_share_one_pending_action(api, monkeypatch):
    user = user_path(api)
    messages_in_flight = Barrier(2)

    def interpret(*args, **kwargs):
        messages_in_flight.wait(timeout=5)
        return ExtractedAssistantIntent(
            intent="create_transaction", kind="expense", confidence=0.95,
            description="Despesa fictícia", amount=Decimal("10.00"), payment_method="pix",
        )

    monkeypatch.setattr(assistant, "extract_intent", interpret)
    request = {"message": "Despesa fictícia", "source_message_id": "origem-concorrente"}
    url = f"{user}/assistant/messages"
    results = race(lambda: api.post(url, json=request), lambda: api.post(url, json=request))
    assert all(result.status_code == 200 for result in results)
    assert len({result.json()["pending_action"]["id"] for result in results}) == 1
    assert len(api.get(f"{user}/assistant/pending").json()) == 1
    assert api.get(f"{user}/transactions").json()["total"] == 0


@pytest.mark.parametrize("kind", ["transaction", "investment"])
def test_concurrent_direct_retries_keep_one_effect(api, kind):
    user = user_path(api)
    payload = {"amount": "20.19", "source_message_id": "evento-ficticio"}
    if kind == "transaction":
        payload.update(kind="expense", description="Teste", payment_method="credit", installments=2,
                       category_name="Categoria de concorrência")
    else:
        payload["investment_type"] = "Tipo fictício"
    url = f"{user}/{kind}s"
    responses = race(lambda: api.post(url, json=payload), lambda: api.post(url, json=payload))
    assert sorted(response.status_code for response in responses) == [200, 201]
    assert api.get(url).json()["total"] == (2 if kind == "transaction" else 1)


@pytest.mark.parametrize("kind", ["transaction", "investment"])
def test_failed_commit_rolls_back_ledger_history_and_receipt(api, monkeypatch, kind):
    user = user_path(api)
    pending_id = make_pending(api, monkeypatch, user, kind)
    original_commit = Session.commit

    def broken_commit(session):
        if any(isinstance(row, PendingAction) and row.status == "confirmed" for row in session.dirty):
            session.flush()  # Falha depois de emitir as escritas, antes do commit.
            raise RuntimeError("falha fictícia de commit")
        return original_commit(session)

    request = {"message": "Sim", "source_message_id": "resposta-ficticia"}
    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", broken_commit)
        with pytest.raises(RuntimeError, match="falha fictícia de commit"):
            api.post(f"{user}/assistant/messages", json=request)
    assert api.get(f"{user}/{kind}s").json()["total"] == 0
    assert api.get(f"{user}/history").json() == []
    assert api.get(f"{user}/assistant/pending").json()[0]["id"] == pending_id
    assert api.post(f"{user}/assistant/messages", json=request).json()["status"] == "confirmed"
    assert api.get(f"{user}/{kind}s").json()["total"] == 1


def test_reply_replay_after_process_restart_cannot_confirm_new_action(api, monkeypatch):
    user = user_path(api)
    old_id = make_pending(api, monkeypatch, user)
    reply = {"message": "Sim", "source_message_id": "resposta-do-primeiro"}
    assert api.post(f"{user}/assistant/messages", json=reply).json()["status"] == "confirmed"
    new_id = make_pending(api, monkeypatch, user, origin="segunda-operacao")
    assert old_id != new_id

    # Outro processo importa a aplicação, migra no lifespan e usa conexões próprias.
    code = """
import json
import sys
from fastapi.testclient import TestClient
from app.main import app
user = sys.argv[1]
with TestClient(app) as client:
    result = client.post(f'{user}/assistant/messages',
                         json={'message': 'Sim', 'source_message_id': 'resposta-do-primeiro'})
    pending = client.get(f'{user}/assistant/pending')
    ledger = client.get(f'{user}/transactions')
    print(json.dumps([result.status_code, result.json(), pending.json(), ledger.json()['total']]))
"""
    env = {**os.environ, "DATABASE_URL": settings.database_url, "API_KEY": "", "APP_ENV": "test",
           "GEMINI_API_KEY": ""}
    restarted = subprocess.run(
        [sys.executable, "-B", "-c", code, user], cwd=BASE_DIR, env=env,
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=25,
    )
    status, response, pending, count = json.loads(restarted.stdout)
    assert status == 200 and response["pending_action"]["id"] == old_id
    assert [item["id"] for item in pending] == [new_id]
    assert count == 1


def test_historical_partial_confirmation_reuses_existing_entry(api, monkeypatch):
    user = user_path(api)
    action_id = make_pending(api, monkeypatch, user)
    legacy = api.post(f"{user}/transactions", json={
        "kind": "expense", "description": "Despesa fictícia histórica", "amount": "12.50",
        "payment_method": "pix", "source_message_id": f"assistant-pending:{action_id}",
    })
    assert legacy.status_code == 201
    url = f"{user}/assistant/actions/{action_id}"
    assert api.post(f"{url}/cancel").status_code == 422
    assert api.patch(url, json={"amount": "99.99"}).status_code == 422
    result = api.post(f"{url}/confirm")
    assert result.status_code == 200 and result.json()["data"]["duplicated"] is True
    assert api.get(f"{user}/transactions").json()["total"] == 1


def test_upgrade_052_preserves_existing_awaiting_confirmation(tmp_path, monkeypatch):
    path = tmp_path / "legacy-052.sqlite"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{path.as_posix()}")
    config = Config(str(BASE_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BASE_DIR / "alembic"))
    config.attributes["configure_logger"] = False
    command.upgrade(config, "0003_pending_actions")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO users VALUES (?, ?, ?, ?)",
                   ("user-052", "0000000000003", "Fictício", "2026-12-03"))
        db.execute(
            "INSERT INTO pending_actions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("action-052", "user-052", "transaction", "awaiting_confirmation", "Despesa fictícia",
             '{"amount":"12.50"}', "origem-052", "2026-12-03", "2026-12-03", "2026-12-04", None),
        )
    command.upgrade(config, "head")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("0005_whatsapp_replies",)
        assert db.execute("SELECT id, status, payload_json FROM pending_actions").fetchone() == (
            "action-052", "awaiting_confirmation", '{"amount":"12.50"}',
        )
        assert db.execute("SELECT COUNT(*) FROM assistant_message_receipts").fetchone() == (0,)
        assert "reply_text" in {row[1] for row in db.execute("PRAGMA table_info(message_events)")}
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_category_name_checked_in_business_layer(api):
    user_id = user_path(api).rsplit("/", 1)[1]
    with SessionLocal() as db:
        category = categories.create_category(db, user_id, "   Material   escolar   ", "expense")
        for name in ("", " \t\n", "\u00a0\u2003"):
            with pytest.raises(BusinessRuleError):
                categories.create_category(db, user_id, name, "expense")
            with pytest.raises(BusinessRuleError):
                categories.rename_category(db, user_id, category.id, name)
            with pytest.raises(BusinessRuleError):
                categories.get_or_create(db, user_id, name, "expense")
        assert category.name == "Material escolar"


def response_for(raw):
    return BytesIO(json.dumps({"candidates": [{"finishReason": "STOP", "content": {
        "parts": [{"text": raw}],
    }}]}).encode())


def test_structured_contract_nullable_fields_and_exact_money(gemini, monkeypatch):
    def respond(request, *, timeout):
        body = json.loads(request.data)
        schema = body["generationConfig"]["responseJsonSchema"]
        assert schema["additionalProperties"] is False
        assert {"intent", "confidence"} <= set(schema["required"])
        assert timeout == 3.25
        return response_for(
            '{"intent":"create_transaction","kind":"expense","confidence":0.9,'
            '"amount":"R$ 1.234,56","expense_nature":null,"installments":null}'
        )

    monkeypatch.setattr(settings, "gemini_timeout_seconds", 3.25)
    monkeypatch.setattr(gemini, "urlopen", respond)
    result = gemini.extract_intent("Despesa fictícia")
    assert result.amount == Decimal("1234.56")
    assert result.installments == 1 and result.expense_nature == "eventual"


@pytest.mark.parametrize("bad", [
    '{"intent":"create_transaction","amount":"1.234"}',
    '{"intent":"create_transaction","amount":true}',
    '{"intent":"create_transaction","amount":"15,999"}',
    '{"intent":"query_summary","amount":23}',
    '{"intent":"unknown","intent":"create_transaction"}',
    '{"intent":"confirm"}',
    '{"intent":"unknown","confirm":true}',
])
def test_invalid_or_ambiguous_provider_payload_never_retried(gemini, monkeypatch, bad):
    calls = []

    def respond(request, *, timeout):
        calls.append(request)
        return response_for(bad)

    monkeypatch.setattr(gemini, "urlopen", respond)
    with pytest.raises(AIProviderError) as exc:
        gemini.extract_intent("Texto fictício")
    assert exc.value.reason == "invalid_interpretation" and len(calls) == 1


def test_retry_backoff_jitter_and_attempt_quota(gemini, monkeypatch):
    sleeps, calls = [], []

    def respond(request, *, timeout):
        calls.append(request)
        if len(calls) < 3:
            raise HTTPError(request.full_url, 503, "fictício", {}, None)
        return response_for('{"intent":"unknown","confidence":0.0}')

    monkeypatch.setattr(gemini, "urlopen", respond)
    monkeypatch.setattr(gemini.time, "sleep", sleeps.append)
    assert gemini.extract_intent("Texto fictício").intent == "unknown"
    assert sleeps == [0.625, 1.125] and len(gemini._request_times) == 3


def test_retry_uses_local_rate_budget(gemini, monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "gemini_requests_per_minute", 1)

    def respond(request, *, timeout):
        calls.append(request)
        raise HTTPError(request.full_url, 503, "fictício", {}, None)

    monkeypatch.setattr(gemini, "urlopen", respond)
    monkeypatch.setattr(gemini.time, "sleep", lambda _: None)
    with pytest.raises(AIProviderError) as exc:
        gemini.extract_intent("Texto fictício")
    assert exc.value.reason == "local_rate_limit" and len(calls) == 1


@pytest.mark.parametrize(("status", "body", "headers", "error_class", "reason"), [
    (400, b'{"error":{"details":[{"reason":"API_KEY_INVALID"}]}}', {}, AIConfigurationError, "invalid_key"),
    (400, b'{"error":{"message":"ficticio"}}', {}, AIProviderError, "request_rejected"),
    (403, b"", {}, AIConfigurationError, "access_denied"),
    (404, b"", {}, AIConfigurationError, "model_unavailable"),
    (429, b"", {}, AIProviderError, "provider_rate_limit"),
    (429, b"", {"Retry-After": "45"}, AIProviderError, "provider_rate_limit"),
])
def test_error_diagnostics_and_retry_after(gemini, monkeypatch, caplog, status, body, headers, error_class, reason):
    calls = []

    def respond(request, *, timeout):
        calls.append(request)
        raise HTTPError(request.full_url, status, settings.gemini_api_key, headers, BytesIO(body))

    monkeypatch.setattr(gemini, "urlopen", respond)
    monkeypatch.setattr(gemini.time, "sleep", lambda _: pytest.fail("Erro não deveria aguardar retry"))
    with pytest.raises(error_class) as exc:
        gemini.extract_intent("Texto fictício")
    assert exc.value.reason == reason and exc.value.provider_status == status
    assert len(calls) == 1 and settings.gemini_api_key not in caplog.text
    if headers:
        with pytest.raises(AIProviderError) as cooldown:
            gemini.extract_intent("Texto fictício")
        assert cooldown.value.reason == "provider_cooldown" and len(calls) == 1


def test_env_precedence_is_reported_without_key_or_values(tmp_path, monkeypatch, caplog):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=do-arquivo-ficticia\nGEMINI_MODEL=gemini-3.1-flash-lite\n", encoding="utf-8")
    monkeypatch.setenv("GEMINI_API_KEY", "do-processo-ficticia")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    with caplog.at_level(logging.WARNING):
        result = Settings(_env_file=env_file)
    assert result.gemini_api_key == "do-processo-ficticia" and result.gemini_model == "gemini-3.1-flash-lite"
    assert "GEMINI_API_KEY" in caplog.text
    assert "do-processo-ficticia" not in caplog.text + repr(result)
    assert "do-arquivo-ficticia" not in caplog.text


def test_untrusted_model_or_quoted_yes_cannot_post(api, monkeypatch, gemini):
    user = user_path(api)
    pending = make_pending(api, monkeypatch, user)
    monkeypatch.setattr(assistant, "extract_intent", gemini.extract_intent)
    monkeypatch.setattr(gemini, "urlopen", lambda *args, **kwargs: response_for('{"intent":"confirm"}'))
    response = api.post(f"{user}/assistant/messages", json={"message": '"Sim"'})
    assert response.status_code == 502 and response.json()["code"] == "invalid_interpretation"
    assert api.get(f"{user}/transactions").json()["total"] == 0
    assert api.get(f"{user}/assistant/pending").json()[0]["id"] == pending


def test_503_after_all_attempts_preserves_existing_pending(api, gemini, monkeypatch):
    user = user_path(api)
    pending_id = make_pending(api, monkeypatch, user)
    monkeypatch.setattr(assistant, "extract_intent", gemini.extract_intent)
    calls = []

    def unavailable(request, *, timeout):
        calls.append(request)
        raise HTTPError(request.full_url, 503, "Serviço fictício indisponível", {}, None)

    monkeypatch.setattr(gemini, "urlopen", unavailable)
    monkeypatch.setattr(gemini.time, "sleep", lambda _: None)
    before = api.get(f"{user}/assistant/pending").json()
    response = api.post(f"{user}/assistant/messages", json={"message": "Corrija o valor para 10 reais."})
    assert response.status_code == 502
    assert response.json()["code"] == "provider_unavailable" and response.json()["provider_status"] == 503
    assert len(calls) == 3 and before[0]["id"] == pending_id
    assert api.get(f"{user}/assistant/pending").json() == before
    assert api.get(f"{user}/transactions").json()["total"] == 0

