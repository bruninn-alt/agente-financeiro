"""Teste real com dados ficticios. Execute: python -m scripts.test_gemini_live."""
from decimal import Decimal

from app.integrations.gemini_client import extract_intent
from app.services.errors import AIConfigurationError, AIProviderError


def main() -> int:
    try:
        result = extract_intent("Comprei um caderno por R$ 12,50 no Pix hoje.")
    except (AIConfigurationError, AIProviderError) as exc:
        print(f"Teste Gemini falhou: {exc}")
        return 1
    print(f"Gemini REST respondeu: intent={result.intent}; amount={result.amount}; payment_method={result.payment_method}")
    if (result.intent != "create_transaction" or result.kind != "expense"
            or result.amount != Decimal("12.50") or result.payment_method != "pix"):
        print("A API respondeu, mas a extracao nao correspondeu aos dados ficticios esperados.")
        return 1
    print("Teste real concluido. Nenhum dado foi persistido no banco.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
