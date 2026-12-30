from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.utils.money import format_brl, split_cents, to_cents


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def make_user(client, name="Teste") -> str:
    number = f"5511{uuid4().int % 10**9:09d}"
    r = client.post("/users", json={"whatsapp_number": number, "display_name": name})
    assert r.status_code == 201, r.text
    return r.json()["user"]["id"]


def tx(client, uid, **body):
    base = {"kind": "expense", "description": "Teste", "amount": "10.00",
            "payment_method": "debit", "transaction_date": "2026-11-10"}
    base.update(body)
    return client.post(f"/users/{uid}/transactions", json=base)


# ---------- utilidades ----------
def test_money_helpers():
    assert to_cents(Decimal("45.00")) == 4500
    assert to_cents(Decimal("0.07")) == 7
    assert format_brl(123456789) == "R$ 1.234.567,89"
    assert format_brl(5) == "R$ 0,05"
    assert split_cents(10000, 3) == [3334, 3333, 3333]
    assert sum(split_cents(99999, 7)) == 99999


# ---------- usuários e categorias ----------
def test_user_creation_is_idempotent_and_seeds_categories(client):
    number = f"5521{uuid4().int % 10**9:09d}"
    a = client.post("/users", json={"whatsapp_number": f"+{number}"})
    b = client.post("/users", json={"whatsapp_number": number})
    assert a.status_code == 201 and b.status_code == 200
    assert a.json()["user"]["id"] == b.json()["user"]["id"]
    cats = client.get(f"/users/{a.json()['user']['id']}/categories").json()
    assert {"Alimentação", "Salário", "Outros"} <= {c["name"] for c in cats}


def test_invalid_whatsapp_number_rejected(client):
    assert client.post("/users", json={"whatsapp_number": "123"}).status_code == 422


def test_unknown_user_returns_404(client):
    assert client.get("/users/nao-existe/transactions").status_code == 404


# ---------- lançamentos ----------
def test_create_debit_expense_with_category(client):
    uid = make_user(client)
    r = tx(client, uid, description="Almoço", amount="45.00", category_name="alimentação")
    assert r.status_code == 201
    item = r.json()["transactions"][0]
    assert item["amount_cents"] == 4500 and item["amount_brl"] == "R$ 45,00"
    assert item["category"] == "Alimentação"  # reaproveitou a existente (sem diferenciar maiúsculas)
    assert item["invoice_month"] is None


def test_new_category_is_created_on_the_fly(client):
    uid = make_user(client)
    assert tx(client, uid, category_name="Pet").json()["transactions"][0]["category"] == "Pet"
    names = [c["name"] for c in client.get(f"/users/{uid}/categories").json()]
    assert "Pet" in names


def test_expense_requires_payment_method(client):
    uid = make_user(client)
    r = client.post(f"/users/{uid}/transactions",
                    json={"kind": "expense", "description": "x", "amount": "5"})
    assert r.status_code == 422


@pytest.mark.parametrize("bad", ["0", "-5", "10.999", "abc"])
def test_invalid_amounts_rejected(client, bad):
    uid = make_user(client)
    assert tx(client, uid, amount=bad).status_code == 422


def test_income_cannot_be_credit(client):
    uid = make_user(client)
    assert tx(client, uid, kind="income", payment_method="credit").status_code == 422


def test_installments_only_for_credit(client):
    uid = make_user(client)
    assert tx(client, uid, payment_method="debit", installments=3).status_code == 422


def test_credit_installments_split_dates_and_invoices(client):
    uid = make_user(client)
    r = tx(client, uid, description="Notebook", amount="1000.00", payment_method="credit",
           installments=3, card_name="Nubank", transaction_date="2026-11-30", invoice_month="2026-12")
    assert r.status_code == 201
    items = r.json()["transactions"]
    assert [i["amount_cents"] for i in items] == [33334, 33333, 33333]
    assert sum(i["amount_cents"] for i in items) == 100000
    assert [i["invoice_month"] for i in items] == ["2026-12", "2027-01", "2027-02"]
    assert [i["transaction_date"] for i in items] == ["2026-11-30", "2026-12-30", "2027-01-30"]
    assert all(i["purchase_date"] == "2026-11-30" for i in items)
    assert [i["installment_number"] for i in items] == [1, 2, 3]
    assert len({i["installment_group_id"] for i in items}) == 1


def test_installment_date_clamps_to_month_end(client):
    uid = make_user(client)
    items = tx(client, uid, amount="300", payment_method="credit", installments=3,
               transaction_date="2026-12-31").json()["transactions"]
    assert [i["transaction_date"] for i in items] == ["2026-12-31", "2027-01-31", "2027-02-28"]


def test_duplicate_message_does_not_create_twice(client):
    uid = make_user(client)
    first = tx(client, uid, source_message_id="wamid.ABC")
    second = tx(client, uid, source_message_id="wamid.ABC")
    assert first.status_code == 201 and first.json()["duplicated"] is False
    assert second.status_code == 200 and second.json()["duplicated"] is True
    assert first.json()["transactions"][0]["id"] == second.json()["transactions"][0]["id"]
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 1


def test_duplicate_message_with_installments(client):
    uid = make_user(client)
    body = dict(amount="90", payment_method="credit", installments=3, source_message_id="wamid.PARC")
    tx(client, uid, **body)
    again = tx(client, uid, **body)
    assert again.json()["duplicated"] is True and len(again.json()["transactions"]) == 3
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 3


def test_same_message_id_allowed_for_different_users(client):
    a, b = make_user(client), make_user(client)
    assert tx(client, a, source_message_id="wamid.X").status_code == 201
    assert tx(client, b, source_message_id="wamid.X").status_code == 201


def test_list_filters(client):
    uid = make_user(client)
    tx(client, uid, description="A", amount="10", payment_method="pix", category_name="Lazer")
    tx(client, uid, description="B", amount="20", payment_method="debit", category_name="Lazer")
    tx(client, uid, description="C", amount="30", payment_method="pix", transaction_date="2026-10-05")
    tx(client, uid, kind="income", description="Salário", amount="5000", payment_method="pix",
       category_name="Salário")
    get = lambda q: client.get(f"/users/{uid}/transactions{q}").json()
    assert get("")["total"] == 4
    assert get("?month=2026-11")["total"] == 3
    assert get("?month=2026-11&kind=expense&payment_method=pix")["total"] == 1
    assert get("?category=lazer")["total"] == 2
    assert client.get(f"/users/{uid}/transactions?month=11-2026").status_code == 422


def test_update_transaction_and_history(client):
    uid = make_user(client)
    tid = tx(client, uid, description="Mercado", amount="150.00").json()["transactions"][0]["id"]
    r = client.patch(f"/users/{uid}/transactions/{tid}",
                     json={"amount": "155.50", "category_name": "Alimentação"})
    assert r.status_code == 200
    assert r.json()["amount_cents"] == 15550 and r.json()["updated_at"] is not None
    hist = client.get(f"/users/{uid}/history", params={"entity_id": tid}).json()
    assert {h["action"] for h in hist} == {"create", "update"}
    update = next(h for h in hist if h["action"] == "update")
    assert update["changes"]["amount_cents"] == [15000, 15550]


def test_update_rejects_empty_and_invalid(client):
    uid = make_user(client)
    tid = tx(client, uid).json()["transactions"][0]["id"]
    assert client.patch(f"/users/{uid}/transactions/{tid}", json={}).status_code == 422
    assert client.patch(f"/users/{uid}/transactions/{tid}", json={"amount": None}).status_code == 422
    assert client.patch(f"/users/{uid}/transactions/{tid}", json={"amount": "-1"}).status_code == 422


def test_moving_out_of_credit_clears_card_fields(client):
    uid = make_user(client)
    tid = tx(client, uid, payment_method="credit", card_name="Visa").json()["transactions"][0]["id"]
    r = client.patch(f"/users/{uid}/transactions/{tid}", json={"payment_method": "debit"}).json()
    assert r["card_name"] is None and r["invoice_month"] is None


def test_soft_delete_hides_but_keeps_history(client):
    uid = make_user(client)
    tid = tx(client, uid).json()["transactions"][0]["id"]
    assert client.delete(f"/users/{uid}/transactions/{tid}").json() == {"deleted": 1}
    assert client.get(f"/users/{uid}/transactions/{tid}").status_code == 404
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 0
    assert "delete" in {h["action"] for h in client.get(f"/users/{uid}/history").json()}


def test_delete_all_installments(client):
    uid = make_user(client)
    items = tx(client, uid, amount="300", payment_method="credit", installments=3).json()["transactions"]
    assert client.delete(f"/users/{uid}/transactions/{items[1]['id']}?all_installments=true").json() == {"deleted": 3}
    assert client.get(f"/users/{uid}/transactions").json()["total"] == 0


def test_user_cannot_touch_another_users_data(client):
    a, b = make_user(client), make_user(client)
    tid = tx(client, a).json()["transactions"][0]["id"]
    assert client.get(f"/users/{b}/transactions/{tid}").status_code == 404
    assert client.patch(f"/users/{b}/transactions/{tid}", json={"notes": "x"}).status_code == 404
    assert client.delete(f"/users/{b}/transactions/{tid}").status_code == 404
    assert client.get(f"/users/{b}/transactions").json()["total"] == 0
    assert client.get(f"/users/{a}/transactions/{tid}").status_code == 200


# ---------- investimentos ----------
def test_investment_lifecycle(client):
    uid = make_user(client)
    r = client.post(f"/users/{uid}/investments", json={
        "investment_type": "CDB", "amount": "500.00", "institution": "Banco Inter",
        "investment_date": "2026-11-12", "yield_note": "105% do CDI", "source_message_id": "wamid.INV1"})
    assert r.status_code == 201
    inv = r.json()["investment"]
    assert inv["amount_brl"] == "R$ 500,00" and inv["current_balance_cents"] is None
    again = client.post(f"/users/{uid}/investments", json={
        "investment_type": "CDB", "amount": "500.00", "source_message_id": "wamid.INV1"})
    assert again.status_code == 200 and again.json()["duplicated"] is True

    upd = client.patch(f"/users/{uid}/investments/{inv['id']}", json={"current_balance": "512.30"})
    assert upd.json()["current_balance_cents"] == 51230
    client.post(f"/users/{uid}/investments", json={"investment_type": "Tesouro Direto", "amount": "250",
                                                   "investment_date": "2026-10-01"})
    assert client.get(f"/users/{uid}/investments?year=2026").json()["total_invested_cents"] == 75000
    assert client.get(f"/users/{uid}/investments?month=2026-11").json()["total_invested_cents"] == 50000
    assert client.delete(f"/users/{uid}/investments/{inv['id']}").status_code == 200
    assert client.get(f"/users/{uid}/investments").json()["total"] == 1


def test_investments_are_not_counted_as_expenses(client):
    uid = make_user(client)
    client.post(f"/users/{uid}/investments", json={"investment_type": "CDB", "amount": "500",
                                                   "investment_date": "2026-11-12"})
    s = client.get(f"/users/{uid}/summary?month=2026-11").json()
    assert s["expenses_cents"] == 0 and s["invested_cents"] == 50000


# ---------- resumo ----------
def test_monthly_summary_matches_database(client):
    uid = make_user(client)
    tx(client, uid, kind="income", description="Salário", amount="5000", payment_method="pix", category_name="Salário")
    tx(client, uid, description="Mercado", amount="150", payment_method="credit", category_name="Alimentação")
    tx(client, uid, description="Almoço", amount="45", payment_method="debit", category_name="Alimentação")
    tx(client, uid, description="Uber", amount="30", payment_method="pix", category_name="Transporte")
    tx(client, uid, description="Notebook", amount="600", payment_method="credit", installments=3,
       category_name="Compras", transaction_date="2026-11-20", invoice_month="2026-12")
    tx(client, uid, description="Outro mês", amount="999", payment_method="pix", transaction_date="2026-10-02")
    client.post(f"/users/{uid}/investments", json={"investment_type": "CDB", "amount": "400",
                                                   "investment_date": "2026-11-15"})
    s = client.get(f"/users/{uid}/summary?month=2026-11").json()
    assert s["income_cents"] == 500000
    # 150 + 45 + 30 + (1ª parcela do notebook = 200)
    assert s["expenses_cents"] == 42500
    assert s["invested_cents"] == 40000
    assert s["balance_cents"] == 500000 - 42500 - 40000
    methods = {m["name"]: m["total_cents"] for m in s["by_payment_method"]}
    assert methods == {"Crédito": 35000, "Débito": 4500, "Pix": 3000}
    cats = {c["name"]: c["total_cents"] for c in s["by_category"]}
    assert cats == {"Alimentação": 19500, "Compras": 20000, "Transporte": 3000}
    # Faturas: mercado (nov/2026, mês da compra) + 3 parcelas do notebook (dez, jan, fev)
    invoices = {i["invoice_month"]: i["total_cents"] for i in s["credit_invoices"]}
    assert invoices == {"2026-11": 15000, "2026-12": 20000, "2027-01": 20000, "2027-02": 20000}


def test_summary_is_isolated_and_empty_month_is_zero(client):
    a, b = make_user(client), make_user(client)
    tx(client, a, amount="100")
    s = client.get(f"/users/{b}/summary?month=2026-11").json()
    assert s["expenses_cents"] == 0 and s["by_category"] == [] and s["transaction_count"] == 0


def test_summary_invalid_month(client):
    uid = make_user(client)
    assert client.get(f"/users/{uid}/summary?month=novembro").status_code == 422


# ---------- segurança ----------
def test_api_key_is_enforced_when_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "chave-secreta-de-teste")
    assert client.post("/users", json={"whatsapp_number": "5511999990001"}).status_code == 401
    assert client.post("/users", json={"whatsapp_number": "5511999990001"},
                       headers={"X-API-Key": "errada"}).status_code == 401
    ok = client.post("/users", json={"whatsapp_number": "5511999990001"},
                     headers={"X-API-Key": "chave-secreta-de-teste"})
    assert ok.status_code in (200, 201)
    assert client.get("/health").status_code == 200  # health continua público


def test_api_refuses_to_run_in_production_without_key(client, monkeypatch):
    monkeypatch.setattr(settings, "api_key", "")
    monkeypatch.setattr(settings, "app_env", "production")
    assert client.post("/users", json={"whatsapp_number": "5511999990002"}).status_code == 503
