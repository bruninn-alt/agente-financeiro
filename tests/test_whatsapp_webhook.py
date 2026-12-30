import hashlib
import hmac
import json
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import settings
from app.db.session import SessionLocal
from app.main import app
from app.models import MessageEvent, Transaction, User
from app.schemas.assistant import ExtractedAssistantIntent


def _signed_post(client, payload, secret):
    body = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/webhooks/whatsapp",
        content=body,
        headers={"content-type": "application/json", "x-hub-signature-256": f"sha256={signature}"},
    )


def _event(sender, message_id, message, *, name="Pessoa Teste"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "phone-id-fake"},
            "contacts": [{"wa_id": sender, "profile": {"name": name}}],
            "messages": [{"from": sender, "id": message_id, "type": "text", "text": {"body": message}}],
        }}]}],
    }


def _setup(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_verify_token", "verify-test-only")
    monkeypatch.setattr(settings, "whatsapp_app_secret", "app-secret-test-only")
    monkeypatch.setattr(settings, "whatsapp_token", "token-test-only")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "phone-id-fake")
    sent = []
    from app.api.routes import whatsapp
    monkeypatch.setattr(whatsapp, "send_text_message", lambda to, text: sent.append((to, text)))
    return sent


def test_webhook_verification_compares_verify_token(monkeypatch):
    _setup(monkeypatch)
    with TestClient(app) as client:
        ok = client.get("/webhooks/whatsapp", params={
            "hub.mode": "subscribe", "hub.verify_token": "verify-test-only", "hub.challenge": "12345",
        })
        denied = client.get("/webhooks/whatsapp", params={
            "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345",
        })
    assert ok.status_code == 200 and ok.text == "12345"
    assert denied.status_code == 403


def test_invalid_signature_is_rejected_before_database_or_sender(monkeypatch):
    sent = _setup(monkeypatch)
    sender = f"55119{uuid4().int % 10**8:08d}"
    event_id = f"wamid.invalid.{uuid4()}"
    with TestClient(app) as client:
        response = client.post("/webhooks/whatsapp", json=_event(sender, event_id, "oi"),
                               headers={"x-hub-signature-256": "sha256=bad"})
    assert response.status_code == 401
    assert not sent
    with SessionLocal() as db:
        assert db.query(MessageEvent).filter_by(provider_message_id=event_id).first() is None
        assert db.query(User).filter_by(whatsapp_number=sender).first() is None


def test_first_contact_requires_explicit_signup_then_finance_flow_is_confirmed(monkeypatch):
    sent = _setup(monkeypatch)
    sender = f"55119{uuid4().int % 10**8:08d}"
    signup_id = f"wamid.signup.{uuid4()}"
    expense_id = f"wamid.expense.{uuid4()}"
    confirmation_id = f"wamid.confirm.{uuid4()}"
    from app.services import assistant as assistant_service
    monkeypatch.setattr(assistant_service, "extract_intent", lambda message, context=None: ExtractedAssistantIntent(
        intent="create_transaction", confidence=0.99, kind="expense", description="Café",
        amount=Decimal("12.50"), payment_method="pix",
    ))

    with TestClient(app) as client:
        # Unknown senders receive a single-step opt-in prompt and are not enrolled automatically.
        response = _signed_post(client, _event(sender, f"wamid.prompt.{uuid4()}", "Olá"), "app-secret-test-only")
        assert response.status_code == 200
        assert "CADASTRAR" in sent[-1][1]
        with SessionLocal() as db:
            assert db.query(User).filter_by(whatsapp_number=sender).first() is None

        response = _signed_post(client, _event(sender, signup_id, "CADASTRAR"), "app-secret-test-only")
        assert response.status_code == 200
        assert "Cadastro concluído" in sent[-1][1]
        with SessionLocal() as db:
            user = db.query(User).filter_by(whatsapp_number=sender).one()
            user_id = user.id
            assert user.display_name == "Pessoa Teste"

        response = _signed_post(client, _event(sender, expense_id, "Paguei 12,50 no café via Pix"), "app-secret-test-only")
        assert response.status_code == 200
        assert "Posso confirmar" in sent[-1][1]
        first_preview = sent[-1][1]

        # Duplicate provider delivery reuses the stored reply and never asks Gemini twice.
        response = _signed_post(client, _event(sender, expense_id, "Paguei 12,50 no café via Pix"), "app-secret-test-only")
        assert response.status_code == 200
        assert sent[-1][1] == first_preview

        response = _signed_post(client, _event(sender, confirmation_id, "Sim"), "app-secret-test-only")
        assert response.status_code == 200
        assert "registrado com sucesso" in sent[-1][1]

    with SessionLocal() as db:
        assert db.query(Transaction).filter_by(user_id=user_id).count() == 1
        assert db.query(MessageEvent).filter_by(provider_message_id=expense_id).one().status == "sent"


def test_non_text_message_is_acknowledged_with_supported_format(monkeypatch):
    sent = _setup(monkeypatch)
    sender = f"55119{uuid4().int % 10**8:08d}"
    payload = _event(sender, f"wamid.media.{uuid4()}", "")
    payload["entry"][0]["changes"][0]["value"]["messages"][0]["type"] = "image"
    with TestClient(app) as client:
        response = _signed_post(client, payload, "app-secret-test-only")
    assert response.status_code == 200
    assert "mensagens de texto" in sent[-1][1]


def test_meta_delivery_retry_reuses_persisted_reply_after_send_failure(monkeypatch):
    _setup(monkeypatch)
    sender = f"55119{uuid4().int % 10**8:08d}"
    message_id = f"wamid.retry.{uuid4()}"
    from app.services import assistant as assistant_service
    calls = []
    monkeypatch.setattr(assistant_service, "extract_intent", lambda message, context=None: (
        calls.append(message) or ExtractedAssistantIntent(
            intent="unknown", confidence=0.1,
        )
    ))
    from app.api.routes import whatsapp
    attempts = []

    def send_once_fails(to, text):
        attempts.append((to, text))
        if len(attempts) == 1:
            raise whatsapp.WhatsAppDeliveryError("simulated provider timeout")

    monkeypatch.setattr(whatsapp, "send_text_message", send_once_fails)
    with TestClient(app) as client:
        assert client.post("/users", json={"whatsapp_number": sender}).status_code == 201
        payload = _event(sender, message_id, "Oi")
        first = _signed_post(client, payload, "app-secret-test-only")
        assert first.status_code == 503
        second = _signed_post(client, payload, "app-secret-test-only")
        assert second.status_code == 200
    assert len(calls) == 1
    assert len(attempts) == 2 and attempts[0][1] == attempts[1][1]
    with SessionLocal() as db:
        event = db.query(MessageEvent).filter_by(provider_message_id=message_id).one()
        assert event.status == "sent" and event.reply_text == attempts[0][1]


def test_oversized_text_is_not_forwarded_to_gemini(monkeypatch):
    sent = _setup(monkeypatch)
    sender = f"55119{uuid4().int % 10**8:08d}"
    message_id = f"wamid.long.{uuid4()}"
    from app.services import assistant as assistant_service

    def unexpected_call(*_args, **_kwargs):
        raise AssertionError("texto longo não deve ser encaminhado ao assistente")

    monkeypatch.setattr(assistant_service, "process_message", unexpected_call)
    with TestClient(app) as client:
        assert client.post("/users", json={"whatsapp_number": sender}).status_code == 201
        response = _signed_post(client, _event(sender, message_id, "x" * 4001), "app-secret-test-only")
    assert response.status_code == 200
    assert "4.000 caracteres" in sent[-1][1]
