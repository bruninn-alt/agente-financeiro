"""Demonstração offline: mensagem -> prévia -> confirmação -> consulta.

Executa a API real e as migrations em um banco SQLite temporário. Só a
interpretação do texto é simulada: nenhuma chamada é feita ao Gemini ou ao
WhatsApp, e nenhuma chave é necessária.

    python -m scripts.demo_local
"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_tmp = tempfile.TemporaryDirectory(prefix="agente_demo_", ignore_cleanup_errors=True)
# Definido antes de importar "app": a demonstração nunca usa o banco do .env.
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_tmp.name) / 'demo.db').as_posix()}"
os.environ["APP_ENV"] = "development"
os.environ["API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app.db.session import engine  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.assistant import ExtractedAssistantIntent  # noqa: E402
from app.services import assistant  # noqa: E402

MESSAGE = "Gastei R$ 18,50 no café, no débito"
QUESTION = "Quanto gastei este mês?"


def simulated_interpreter(message: str, context: str | None = None) -> ExtractedAssistantIntent:
    """Ocupa o lugar de gemini_client.extract_intent com respostas fixas."""
    if message == MESSAGE:
        return ExtractedAssistantIntent(
            intent="create_transaction", confidence=0.99, kind="expense", description="Café",
            amount=Decimal("18.50"), payment_method="debit", category_name="Alimentação",
        )
    return ExtractedAssistantIntent(intent="query_summary", confidence=0.99, query_scope="monthly_summary")


def main() -> None:
    assistant.extract_intent = simulated_interpreter
    with TestClient(app) as client:
        user = client.post("/users", json={"whatsapp_number": "5511900000000", "display_name": "Pessoa Fictícia"})
        base = f"/users/{user.json()['user']['id']}"

        def say(text: str, message_id: str) -> dict:
            response = client.post(
                f"{base}/assistant/messages", json={"message": text, "source_message_id": message_id}
            )
            response.raise_for_status()
            print(f"\n> {text}\n{response.json()['reply']}")
            return response.json()

        def total() -> int:
            return client.get(f"{base}/transactions").json()["total"]

        say(MESSAGE, "demo-1")
        print(f"[banco] lançamentos antes da confirmação: {total()}")
        say("Sim", "demo-2")
        item = client.get(f"{base}/transactions").json()["items"][0]
        print(f"[banco] lançamentos: {total()} | amount_cents={item['amount_cents']}")
        say("Sim", "demo-2")
        print(f"[banco] mesma mensagem entregue de novo, lançamentos: {total()}")
        say(QUESTION, "demo-3")

        for amount in ("18.505", "-5"):
            response = client.post(
                f"{base}/transactions",
                json={"kind": "expense", "description": "Inválido", "amount": amount, "payment_method": "pix"},
            )
            print(f"\n[entrada inválida] amount={amount} -> HTTP {response.status_code}")
        print(f"[banco] lançamentos ao final: {total()}")
    engine.dispose()


if __name__ == "__main__":
    main()
