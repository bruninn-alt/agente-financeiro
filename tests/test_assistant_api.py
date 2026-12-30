from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas.assistant import ExtractedAssistantIntent


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def make_user(client: TestClient, number: str = "5511999998888") -> str:
    response = client.post("/users", json={"whatsapp_number": number, "display_name": "Teste"})
    assert response.status_code in (200, 201), response.text
    return response.json()["user"]["id"]


def test_assistant_transaction_waits_for_confirmation_and_is_idempotent(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client)
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.99, kind="expense",
            description="Almoço", amount=Decimal("45.00"), payment_method="debit",
            category_name="Alimentação",
        ),
    )

    response = client.post(
        f"/users/{uid}/assistant/messages",
        json={"message": "Gastei R$ 45 no almoço no débito", "source_message_id": "wamid.assistant.1"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "awaiting_confirmation"
    action_id = body["pending_action"]["id"]
    assert "R$ 45,00" in body["reply"]
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 0

    # Reentrega do mesmo evento não cria uma segunda ação.
    duplicate = client.post(
        f"/users/{uid}/assistant/messages",
        json={"message": "Gastei R$ 45 no almoço no débito", "source_message_id": "wamid.assistant.1"},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["pending_action"]["id"] == action_id

    confirmed = client.post(f"/users/{uid}/assistant/actions/{action_id}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 1

    repeated = client.post(f"/users/{uid}/assistant/actions/{action_id}/confirm")
    assert repeated.status_code == 200
    assert "duplicado" in repeated.json()["reply"].lower()
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 1


def test_assistant_can_confirm_by_replying_sim(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998887")
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.99, kind="expense",
            description="Mercado", amount=Decimal("120.00"), payment_method="pix",
        ),
    )
    prepared = client.post(f"/users/{uid}/assistant/messages", json={"message": "Paguei 120 no mercado via Pix"})
    action_id = prepared.json()["pending_action"]["id"]
    confirmed = client.post(f"/users/{uid}/assistant/messages", json={"message": "Sim"})
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 1


def test_assistant_cancellation_does_not_create_transaction(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998886")
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.99, kind="expense",
            description="Combustível", amount=Decimal("150.00"), payment_method="credit",
        ),
    )
    prepared = client.post(f"/users/{uid}/assistant/messages", json={"message": "Gastei 150 com combustível no crédito"})
    action_id = prepared.json()["pending_action"]["id"]
    cancelled = client.post(f"/users/{uid}/assistant/actions/{action_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 0


def test_assistant_asks_for_missing_information_and_updates_pending(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998885")
    outputs = [
        ExtractedAssistantIntent(intent="create_transaction", confidence=0.95, kind="expense", description="Lanche"),
        ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.95, kind="expense", description="Lanche",
            amount=Decimal("32.50"), payment_method="debit",
        ),
    ]
    monkeypatch.setattr(assistant_service, "extract_intent", lambda message, context=None: outputs.pop(0))

    first = client.post(f"/users/{uid}/assistant/messages", json={"message": "Gastei no lanche"})
    assert first.status_code == 200
    assert first.json()["status"] == "needs_clarification"
    action_id = first.json()["pending_action"]["id"]
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 0

    second = client.post(f"/users/{uid}/assistant/messages", json={"message": "Foi R$ 32,50 no débito"})
    assert second.status_code == 200
    assert second.json()["status"] == "awaiting_confirmation"
    assert second.json()["pending_action"]["id"] == action_id

    confirmed = client.post(f"/users/{uid}/assistant/messages", json={"message": "confirmo"})
    assert confirmed.status_code == 200
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 1


def test_assistant_edit_pending_before_confirmation(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998884")
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.99, kind="expense",
            description="Mercado", amount=Decimal("100.00"), payment_method="pix",
        ),
    )
    prepared = client.post(f"/users/{uid}/assistant/messages", json={"message": "Gastei 100 no mercado"})
    action_id = prepared.json()["pending_action"]["id"]
    edited = client.patch(f"/users/{uid}/assistant/actions/{action_id}", json={"amount": "115.90"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["payload"]["amount"] == "115.90"

    client.post(f"/users/{uid}/assistant/actions/{action_id}/confirm")
    items = client.get(f"/users/{uid}/transactions").json()["items"]
    assert items[0]["amount_cents"] == 11590


def test_assistant_pending_action_is_private_to_user(client, monkeypatch):
    from app.services import assistant as assistant_service

    a = make_user(client, "5511999998883")
    b = make_user(client, "5511999998882")
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.99, kind="expense",
            description="Café", amount=Decimal("12.00"), payment_method="pix",
        ),
    )
    prepared = client.post(f"/users/{a}/assistant/messages", json={"message": "Café 12 no Pix"})
    action_id = prepared.json()["pending_action"]["id"]
    denied = client.post(f"/users/{b}/assistant/actions/{action_id}/confirm")
    assert denied.status_code == 404
    assert client.get(f"/users/{b}/transactions").json()["total"] == 0


def test_assistant_summary_uses_database_values(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998881")
    # Seed through the existing financial endpoint so summary reads actual DB values.
    client.post(
        f"/users/{uid}/transactions",
        json={"kind": "expense", "description": "Alimentação", "amount": "70.00", "payment_method": "debit", "category_name": "Alimentação"},
    )
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="query_summary", confidence=0.99, query_scope="category_spending",
            summary_category="Alimentação",
        ),
    )
    response = client.post(f"/users/{uid}/assistant/messages", json={"message": "Quanto gastei com alimentação este mês?"})
    assert response.status_code == 200
    assert response.json()["status"] == "answered"
    assert "R$ 70,00" in response.json()["reply"]


def test_assistant_gemini_missing_key_returns_clear_error(client, monkeypatch):
    from app.core.config import settings
    uid = make_user(client, "5511999998880")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    response = client.post(f"/users/{uid}/assistant/messages", json={"message": "Gastei R$ 10 no café no Pix"})
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]


def test_investment_requires_confirmation_before_database_write(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998879")
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_investment", confidence=0.98, investment_type="CDB",
            amount=Decimal("500.00"), institution="Banco Inter", yield_note="105% do CDI",
        ),
    )
    prepared = client.post(f"/users/{uid}/assistant/messages", json={"message": "Investi 500 reais em CDB no Banco Inter"})
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["status"] == "awaiting_confirmation"
    assert client.get(f"/users/{uid}/investments").json()["total"] == 0

    action_id = prepared.json()["pending_action"]["id"]
    confirmed = client.post(f"/users/{uid}/assistant/actions/{action_id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert client.get(f"/users/{uid}/investments").json()["total_invested_cents"] == 50000


def test_duplicate_source_message_while_awaiting_details_keeps_correct_state(client, monkeypatch):
    from app.services import assistant as assistant_service

    uid = make_user(client, "5511999998878")
    monkeypatch.setattr(
        assistant_service,
        "extract_intent",
        lambda message, context=None: ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.9, kind="expense", description="Lanche",
        ),
    )
    payload = {"message": "Gastei no lanche", "source_message_id": "wamid.incomplete.1"}
    first = client.post(f"/users/{uid}/assistant/messages", json=payload)
    second = client.post(f"/users/{uid}/assistant/messages", json=payload)
    assert first.json()["status"] == "needs_clarification"
    assert second.json()["status"] == "needs_clarification"
    assert first.json()["pending_action"]["id"] == second.json()["pending_action"]["id"]
