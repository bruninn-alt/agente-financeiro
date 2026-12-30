"""Compara modelos Gemini com os casos fictícios da auditoria de 0.5.1."""
import argparse
import json
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values
from pydantic import ValidationError

from app.core.config import BASE_DIR, Settings
from app.integrations import gemini_client
from app.services.errors import AIError
from app.utils.dates import today_local


CASES = [
    ("almoço", "Gastei 45 reais no almoço no débito.", "create_transaction", "expense", "45.00", "debit"),
    ("salário", "Recebi 2500 reais de salário.", "create_transaction", "income", "2500.00", None),
    ("caderno", "Comprei um caderno por 12,50 no Pix.", "create_transaction", "expense", "12.50", "pix"),
    ("incompleta", "Gastei dinheiro ontem.", "create_transaction", "expense", None, "cash"),
    ("gastos", "Quanto gastei este mês?", "query_summary", None, None, None),
    ("saldo", "Qual é meu saldo?", "query_summary", None, None, None),
]
STOCK_CASE = (
    "script original",
    "Mensagem fictícia de homologação: comprei um caderno por R$ 12,50 no Pix hoje. "
    "Extraia os dados para uma prévia, sem confirmar ou registrar.",
    "create_transaction", "expense", "12.50", "pix",
)
MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
KNOWN_CATEGORIES = {"alimentação", "salário", "educação", "compras", "papelaria", "material escolar"}


def run_case(case):
    label, message, intent, kind, amount, payment = case
    result = {"case": label, "model": gemini_client.settings.gemini_model}
    try:
        actual = gemini_client.extract_intent(message)
    except AIError as exc:
        violations = []
        if isinstance(exc.__cause__, ValidationError):
            fields = gemini_client.GeminiIntentPayload.model_fields
            for item in exc.__cause__.errors(include_input=False, include_context=False, include_url=False):
                field = item["loc"][0] if item["loc"] else None
                violations.append([field if field in fields else "outro", item["type"]])
        return {**result, "ok": False, "reason": exc.reason, "http": exc.provider_status, "validation": violations}

    matches_base = actual.intent == intent and actual.amount == (Decimal(amount) if amount is not None else None)
    ok = matches_base and actual.payment_method == payment and (label == "script original" or actual.kind == kind)
    date_ok = None
    if label == "incompleta":
        date_ok = actual.transaction_date == today_local() - timedelta(days=1)
        ok = ok and date_ok
    if label == "gastos":
        ok = ok and actual.summary_month == today_local().strftime("%Y-%m")
    if intent == "query_summary":
        ok = ok and actual.query_scope in (None, "monthly_summary")

    category = actual.category_name.casefold() if actual.category_name else None
    if category is not None and category not in KNOWN_CATEGORIES:
        category = "outra"
    return {
        **result, "ok": ok, "intent": actual.intent, "kind": actual.kind,
        "amount": str(actual.amount) if actual.amount is not None else None,
        "method": actual.payment_method, "category": category, "date_ok": date_ok,
        "scope": actual.query_scope, "month": actual.summary_month,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--free-confirmed", required=True, action="store_true")
    parser.add_argument("--env-file", type=Path, default=BASE_DIR / ".env")
    args = parser.parse_args()

    config = Settings(_env_file=args.env_file)
    values = {key.casefold(): value for key, value in dotenv_values(args.env_file, interpolate=False).items()}
    file_key = values.get("gemini_api_key")
    if not file_key or not config.gemini_api_key or file_key != config.gemini_api_key:
        print("Chave no .env ausente ou diferente da chave efetiva. Nenhuma requisição realizada.")
        return 2
    if config.gemini_model not in MODELS:
        print("Modelo configurado fora do conjunto de auditoria. Nenhuma requisição realizada.")
        return 2
    print(json.dumps({"configured_model": config.gemini_model, "env_key_matches": True, "attempts_per_case": 1}), flush=True)
    configured_model = config.gemini_model
    gemini_client.settings = config.model_copy(update={"gemini_max_attempts": 1})
    schedule = [(model, case) for model in MODELS for case in CASES]
    schedule.append((configured_model, STOCK_CASE))
    # Usa o limite configurado ou menos, inclusive quando troca de modelo.
    gap = 60 / min(config.gemini_requests_per_minute, 10) + 0.2
    blocked_models = set()
    next_request = 0.0
    failures = 0
    for model, case in schedule:
        if model in blocked_models:
            print(json.dumps({"model": model, "case": case[0], "skipped": "cota ou acesso"}), flush=True)
            failures += 1
            continue
        time.sleep(max(0.0, next_request - time.monotonic()))
        next_request = time.monotonic() + gap
        gemini_client.settings.gemini_model = model
        result = run_case(case)
        if result.get("http") in (401, 403, 404, 429) or result.get("reason") == "provider_cooldown":
            blocked_models.add(model)
        failures += not result["ok"]
        print(json.dumps(result, ensure_ascii=False), flush=True)
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())

