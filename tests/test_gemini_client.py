import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest


def _provider_response(**overrides):
    data = {
        "intent": "create_transaction", "confidence": 0.99, "kind": "expense",
        "description": "Almoço", "amount": "45.00", "transaction_date": None,
        "payment_method": "debit", "category_name": "Alimentação", "expense_nature": "eventual",
        "card_name": None, "installments": 1, "invoice_month": None, "investment_type": None,
        "investment_date": None, "institution": None, "yield_note": None, "query_scope": None,
        "summary_month": None, "summary_year": None, "summary_category": None,
        "summary_payment_method": None,
    }
    data.update(overrides)
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(data, ensure_ascii=False)}]}}]}


def _fake_response(payload):
    return BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def test_gemini_client_uses_rest_and_validates_response(monkeypatch):
    from app.core.config import settings
    from app.integrations import gemini_client

    captured = {}

    def fake_urlopen(request, timeout):
        captured.update(url=request.full_url, headers=dict(request.header_items()),
                        body=json.loads(request.data), timeout=timeout)
        return _fake_response(_provider_response())

    monkeypatch.setattr(settings, "gemini_api_key", "AIza-test-placeholder")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(gemini_client, "urlopen", fake_urlopen)
    monkeypatch.setattr(gemini_client, "_request_times", __import__("collections").deque())

    result = gemini_client.extract_intent("Gastei 45 reais no almoço no débito")

    assert result.intent == "create_transaction"
    assert str(result.amount) == "45.00"
    assert captured["url"].endswith("/models/gemini-3.5-flash-lite:generateContent")
    assert captured["headers"]["X-goog-api-key"] == "AIza-test-placeholder"
    assert captured["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert captured["timeout"] == gemini_client.REQUEST_TIMEOUT_SECONDS
    assert "Data atual:" in captured["body"]["contents"][0]["parts"][0]["text"]


def test_gemini_client_requires_api_key(monkeypatch):
    from app.core.config import settings
    from app.integrations.gemini_client import extract_intent
    from app.services.errors import AIConfigurationError

    monkeypatch.setattr(settings, "gemini_api_key", "")
    with pytest.raises(AIConfigurationError, match="GEMINI_API_KEY"):
        extract_intent("Gastei R$ 20 no almoço")


@pytest.mark.parametrize("error", [
    HTTPError("https://example.invalid", 429, "quota", {}, None),
    URLError("offline"),
    TimeoutError("timeout"),
])
def test_gemini_client_maps_network_and_provider_errors(monkeypatch, error):
    from app.core.config import settings
    from app.integrations import gemini_client
    from app.services.errors import AIProviderError

    monkeypatch.setattr(settings, "gemini_api_key", "AIza-test-placeholder")
    monkeypatch.setattr(gemini_client, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(error))
    monkeypatch.setattr(gemini_client, "_request_times", __import__("collections").deque())
    with pytest.raises(AIProviderError):
        gemini_client.extract_intent("Quanto gastei este mês?")


def _provider_response_extra():
    data = _provider_response()["candidates"][0]["content"]["parts"][0]["text"]
    parsed = json.loads(data)
    parsed["unexpected_operation"] = "delete_all"
    return parsed


@pytest.mark.parametrize("response", [
    {"candidates": [{"content": {"parts": [{"text": "não é JSON"}]}}]},
    {"candidates": [{"content": {"parts": [{"text": json.dumps(_provider_response_extra())}]}}]},
    {"candidates": []},
])
def test_gemini_client_rejects_invalid_or_empty_responses(monkeypatch, response):
    from app.core.config import settings
    from app.integrations import gemini_client
    from app.services.errors import AIProviderError

    monkeypatch.setattr(settings, "gemini_api_key", "AIza-test-placeholder")
    monkeypatch.setattr(gemini_client, "urlopen", lambda *args, **kwargs: _fake_response(response))
    monkeypatch.setattr(gemini_client, "_request_times", __import__("collections").deque())
    with pytest.raises(AIProviderError):
        gemini_client.extract_intent("Mensagem fictícia")


def test_gemini_client_enforces_request_size_and_rate_limit(monkeypatch):
    from collections import deque
    from app.core.config import settings
    from app.integrations import gemini_client
    from app.services.errors import AIProviderError

    monkeypatch.setattr(settings, "gemini_api_key", "AIza-test-placeholder")
    monkeypatch.setattr(gemini_client, "_request_times", deque([__import__("time").monotonic()] * gemini_client.RATE_LIMIT_REQUESTS))
    with pytest.raises(AIProviderError, match="limite local"):
        gemini_client.extract_intent("Mensagem fictícia")

    monkeypatch.setattr(gemini_client, "_request_times", deque())
    with pytest.raises(AIProviderError, match="excede o limite"):
        gemini_client.extract_intent("x" * (gemini_client.MAX_MESSAGE_CHARS + 1))


def test_rejects_incomplete_model_output():
    from app.integrations.gemini_client import _response_text
    response = _provider_response()
    response['candidates'][0]['finishReason'] = 'MAX_TOKENS'
    assert _response_text(json.dumps(response).encode()) == ''


def test_ignores_thought_parts():
    from app.integrations.gemini_client import _response_text
    response = _provider_response()
    candidate = response['candidates'][0]
    candidate['finishReason'] = 'STOP'
    parts = candidate['content']['parts']
    expected = parts[0]['text']
    parts.insert(0, {'thought': True, 'text': 'rascunho interno'})
    assert _response_text(json.dumps(response).encode()) == expected


def test_redirect_cannot_forward_key():
    from urllib.request import Request
    from app.integrations.gemini_client import _NoRedirect
    request = Request('https://generativelanguage.googleapis.com/test', headers={'x-goog-api-key': 'fake'})
    assert _NoRedirect().redirect_request(request, None, 302, 'Found', {}, 'https://example.invalid') is None


def test_live_script_uses_decimal_and_fictitious_message(monkeypatch, capsys):
    from decimal import Decimal
    from scripts import test_gemini_live
    from app.schemas.assistant import ExtractedAssistantIntent

    def fake_extract(message):
        assert 'caderno' in message and '12,50' in message
        return ExtractedAssistantIntent(intent='create_transaction', kind='expense',
                                        amount=Decimal('12.50'), payment_method='pix')

    monkeypatch.setattr(test_gemini_live, 'extract_intent', fake_extract)
    assert test_gemini_live.main() == 0
    assert 'Nenhum dado foi persistido' in capsys.readouterr().out


def test_live_script_handles_missing_key_without_traceback(monkeypatch, capsys):
    from scripts import test_gemini_live
    from app.services.errors import AIConfigurationError
    def fail(message):
        raise AIConfigurationError('Chave ausente')
    monkeypatch.setattr(test_gemini_live, 'extract_intent', fail)
    assert test_gemini_live.main() == 1
    assert 'Chave ausente' in capsys.readouterr().out
