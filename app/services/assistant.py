import json
import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from pydantic import ValidationError

from app.db.session import lock_financial_write
from app.integrations.gemini_client import extract_intent
from app.models import AssistantMessageReceipt, Investment, PendingAction, Transaction, User
from app.schemas.assistant import ExtractedAssistantIntent, PendingActionEdit, PendingActionOut
from app.schemas.investment import InvestmentCreate
from app.schemas.transaction import TransactionCreate
from app.services import investments as investment_service
from app.services import summary as summary_service
from app.services import transactions as transaction_service
from app.services.errors import BusinessRuleError, NotFoundError
from app.utils.dates import month_bounds, parse_month, today_local
from app.utils.money import format_brl, to_cents

logger = logging.getLogger(__name__)
PENDING_TTL = timedelta(minutes=30)
ACTIVE_STATUSES = ("awaiting_details", "awaiting_confirmation")
METHOD_LABELS = {
    "credit": "Crédito", "debit": "Débito", "pix": "Pix", "cash": "Dinheiro",
    "transfer": "Transferência", "other": "Outro",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime) -> datetime:
    # SQLite devolve DateTime sem tzinfo; os valores gravados por este serviço são UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _is_expired(action: PendingAction) -> bool:
    return _as_aware(action.expires_at) <= _utcnow()


def _payload(action: PendingAction) -> dict[str, Any]:
    try:
        value = json.loads(action.payload_json)
    except (TypeError, json.JSONDecodeError) as exc:
        logger.error("Payload inválido em pending_action=%s", action.id)
        raise BusinessRuleError("A ação pendente está inválida. Cancele-a e envie a mensagem novamente.") from exc
    if not isinstance(value, dict):
        raise BusinessRuleError("A ação pendente está inválida. Cancele-a e envie a mensagem novamente.")
    return value


def _to_pending_out(action: PendingAction) -> PendingActionOut:
    return PendingActionOut(
        id=action.id,
        action_type=action.action_type,
        status=action.status,
        original_message=action.original_message,
        payload=_payload(action),
        expires_at=action.expires_at,
        created_at=action.created_at,
    )


def _find_pending(db: Session, user_id: str, action_id: str) -> PendingAction:
    action = db.scalar(
        select(PendingAction).where(PendingAction.id == action_id, PendingAction.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if action is None:
        raise NotFoundError("Ação pendente não encontrada.")
    return action


def _active_pending(db: Session, user_id: str) -> PendingAction | None:
    return db.scalar(
        select(PendingAction)
        .where(
            PendingAction.user_id == user_id,
            PendingAction.status.in_(ACTIVE_STATUSES),
            PendingAction.expires_at > _utcnow(),
        )
        .order_by(PendingAction.created_at.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


def _lock_pending_writes(db: Session, user_id: str) -> None:
    lock_financial_write(db)
    if db.get_bind().dialect.name != "sqlite":
        db.scalar(select(User.id).where(User.id == user_id).with_for_update())


def _record_receipt(db: Session, action: PendingAction, source_message_id: str | None) -> None:
    if source_message_id:
        db.add(AssistantMessageReceipt(
            user_id=action.user_id, action_id=action.id, source_message_id=source_message_id,
        ))


def _validate_action(action_type: str, payload: dict) -> TransactionCreate | InvestmentCreate:
    try:
        if action_type == "transaction":
            return TransactionCreate.model_validate(payload)
        if action_type == "investment":
            return InvestmentCreate.model_validate(payload)
    except ValidationError as exc:
        raise BusinessRuleError("Os dados da ação são inválidos. Revise a prévia antes de confirmar.") from exc
    raise BusinessRuleError("Tipo de operação pendente desconhecido.")


def _check_for_legacy_effect(db: Session, action: PendingAction) -> None:
    model = Transaction if action.action_type == "transaction" else Investment
    existing = db.scalar(select(model.id).where(
        model.user_id == action.user_id, model.source_message_id == f"assistant-pending:{action.id}",
    ).limit(1))
    if existing is not None:
        raise BusinessRuleError(
            "Já existe um registro financeiro associado a esta ação. Revise o registro antes de alterar a pendência."
        )


def _is_affirmative(message: str) -> bool:
    normalized = re.sub(r"[.!]+$", "", message.casefold().strip()).strip()
    return normalized in {"sim", "s", "confirmo", "confirmar", "pode confirmar", "isso", "correto", "ok", "okay", "pode"}


def _is_negative(message: str) -> bool:
    normalized = re.sub(r"[.!]+$", "", message.casefold().strip()).strip()
    return normalized in {"não", "nao", "n", "cancelar", "cancela", "cancele", "desistir", "não confirmar", "nao confirmar"}


def _merge_intent_payload(existing: dict[str, Any], intent: ExtractedAssistantIntent) -> dict[str, Any]:
    result = dict(existing)
    mapping = {
        "kind": intent.kind,
        "description": intent.description,
        "amount": str(intent.amount) if intent.amount is not None else None,
        "transaction_date": intent.transaction_date.isoformat() if intent.transaction_date else None,
        "payment_method": intent.payment_method,
        "category_name": intent.category_name,
        "expense_nature": intent.expense_nature,
        "card_name": intent.card_name,
        "installments": intent.installments,
        "invoice_month": intent.invoice_month,
        "investment_type": intent.investment_type,
        "investment_date": intent.investment_date.isoformat() if intent.investment_date else None,
        "institution": intent.institution,
        "yield_note": intent.yield_note,
    }
    for key, value in mapping.items():
        if value is not None:
            # Preserve non-default details from an earlier turn unless the new message
            # explicitly changes a meaningful field. Values 1/eventual are defaults.
            if key == "installments" and value == 1 and key in result:
                continue
            if key == "expense_nature" and value == "eventual" and key in result:
                continue
            result[key] = value
    return result


def _transaction_missing(payload: dict[str, Any]) -> list[str]:
    missing = []
    if payload.get("kind") not in ("income", "expense"):
        missing.append("se é uma receita ou despesa")
    if not payload.get("description"):
        missing.append("a descrição do lançamento")
    if not payload.get("amount"):
        missing.append("o valor")
    if payload.get("kind") == "expense" and not payload.get("payment_method"):
        missing.append("a forma de pagamento (crédito, débito, Pix ou dinheiro)")
    return missing


def _investment_missing(payload: dict[str, Any]) -> list[str]:
    missing = []
    if not payload.get("investment_type"):
        missing.append("o tipo de investimento (por exemplo, CDB ou Tesouro Direto)")
    if not payload.get("amount"):
        missing.append("o valor investido")
    return missing


def _question_for_missing(missing: list[str]) -> str:
    if len(missing) == 1:
        return f"Para preparar o lançamento, preciso que você informe {missing[0]}."
    return "Para preparar o lançamento, ainda preciso destas informações: " + "; ".join(missing) + "."


def _preview_text(action_type: str, payload: dict[str, Any]) -> str:
    if action_type == "transaction":
        amount = format_brl(to_cents(Decimal(str(payload["amount"]))))
        kind_label = "Receita" if payload["kind"] == "income" else "Despesa"
        lines = [
            "Entendi! Confira os dados que vou registrar:",
            f"Tipo: {kind_label}",
            f"Descrição: {payload['description']}",
            f"Valor: {amount}",
            f"Data: {payload.get('transaction_date') or today_local().isoformat()}",
        ]
        if payload.get("payment_method"):
            lines.append(f"Pagamento: {METHOD_LABELS.get(payload['payment_method'], payload['payment_method'])}")
        if payload.get("category_name"):
            lines.append(f"Categoria: {payload['category_name']}")
        if payload.get("payment_method") == "credit":
            lines.append(f"Parcelas: {payload.get('installments', 1)}")
            if payload.get("card_name"):
                lines.append(f"Cartão: {payload['card_name']}")
        lines.append("\nPosso confirmar? Responda SIM para registrar ou NÃO para cancelar.")
        return "\n".join(lines)

    amount = format_brl(to_cents(Decimal(str(payload["amount"]))))
    lines = [
        "Entendi! Confira o investimento que vou registrar:",
        f"Tipo: {payload['investment_type']}",
        f"Valor: {amount}",
        f"Data: {payload.get('investment_date') or today_local().isoformat()}",
    ]
    if payload.get("institution"):
        lines.append(f"Instituição: {payload['institution']}")
    if payload.get("yield_note"):
        lines.append(f"Rentabilidade informada: {payload['yield_note']}")
    lines.append("\nPosso confirmar? Responda SIM para registrar ou NÃO para cancelar.")
    return "\n".join(lines)


def _serialize_payload(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _new_or_update_pending(
    db: Session,
    user_id: str,
    action_type: str,
    original_message: str,
    payload: dict[str, Any],
    source_message_id: str | None,
    existing: PendingAction | None = None,
):
    missing = _transaction_missing(payload) if action_type == "transaction" else _investment_missing(payload)
    status = "awaiting_details" if missing else "awaiting_confirmation"
    now = _utcnow()

    if existing:
        existing.payload_json = _serialize_payload(payload)
        existing.status = status
        existing.original_message = original_message
        existing.updated_at = now
        existing.expires_at = now + PENDING_TTL
        action = existing
    else:
        action = PendingAction(
            user_id=user_id,
            action_type=action_type,
            status=status,
            original_message=original_message,
            payload_json=_serialize_payload(payload),
            origin_message_id=source_message_id,
            created_at=now,
            updated_at=now,
            expires_at=now + PENDING_TTL,
        )
        db.add(action)
    db.flush()
    _record_receipt(db, action, source_message_id)
    db.commit()

    if missing:
        reply = _question_for_missing(missing)
        response_status = "needs_clarification"
    else:
        reply = _preview_text(action_type, payload)
        response_status = "awaiting_confirmation"
    return {
        "status": response_status,
        "reply": reply,
        "intent": f"create_{action_type}",
        "pending_action": _to_pending_out(action),
        "data": None,
    }


def _summary_reply(db: Session, user_id: str, intent: ExtractedAssistantIntent) -> dict[str, Any]:
    scope = intent.query_scope or "monthly_summary"
    month = intent.summary_month or today_local().strftime("%Y-%m")
    summary = summary_service.monthly_summary(db, user_id, month)

    if scope == "category_spending":
        wanted = (intent.summary_category or "").casefold()
        item = next((x for x in summary.by_category if x.name.casefold() == wanted), None)
        total = item.total_brl if item else "R$ 0,00"
        label = intent.summary_category or "essa categoria"
        reply = f"No mês {month}, seus gastos com {label} foram de {total}."
    elif scope == "payment_spending":
        wanted = intent.summary_payment_method
        item = next((x for x in summary.by_payment_method if x.name.casefold() == METHOD_LABELS.get(wanted or "", "").casefold()), None)
        total = item.total_brl if item else "R$ 0,00"
        label = METHOD_LABELS.get(wanted or "", "essa forma de pagamento")
        reply = f"No mês {month}, seus gastos por {label} foram de {total}."
    elif scope == "largest_expense":
        start, end = month_bounds(parse_month(month))
        largest = db.scalar(
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                Transaction.kind == "expense",
                Transaction.deleted_at.is_(None),
                Transaction.transaction_date >= start,
                Transaction.transaction_date < end,
            )
            .order_by(Transaction.amount_cents.desc(), Transaction.transaction_date.desc())
            .limit(1)
        )
        if largest:
            reply = f"Sua maior despesa em {month} foi {largest.description}, no valor de {format_brl(largest.amount_cents)}."
        else:
            reply = f"Não encontrei despesas registradas em {month}."
    elif scope == "investments_year":
        year = intent.summary_year or today_local().year
        start = datetime(year, 1, 1).date()
        end = datetime(year + 1, 1, 1).date()
        total = db.scalar(
            select(func.coalesce(func.sum(Investment.amount_cents), 0)).where(
                Investment.user_id == user_id,
                Investment.deleted_at.is_(None),
                Investment.investment_date >= start,
                Investment.investment_date < end,
            )
        ) or 0
        reply = f"Em {year}, você investiu {format_brl(total)} de acordo com os registros do seu banco de dados."
    else:
        reply = (
            f"Resumo financeiro de {summary.month}:\n"
            f"Receitas: {summary.income_brl}\n"
            f"Despesas: {summary.expenses_brl}\n"
            f"Investimentos: {summary.invested_brl}\n"
            f"Saldo após despesas e investimentos: {summary.balance_brl}\n"
            f"Lançamentos: {summary.transaction_count}."
        )
    return {
        "status": "answered",
        "reply": reply,
        "intent": "query_summary",
        "pending_action": None,
        "data": summary.model_dump(mode="json"),
    }


def _get_existing_by_origin(db: Session, user_id: str, source_message_id: str | None) -> PendingAction | None:
    if not source_message_id:
        return None
    receipt = db.get(AssistantMessageReceipt, (user_id, source_message_id))
    if receipt:
        return _find_pending(db, user_id, receipt.action_id)
    return db.scalar(
        select(PendingAction).where(
            PendingAction.user_id == user_id,
            PendingAction.origin_message_id == source_message_id,
        )
    )


def _duplicate_action_response(action: PendingAction) -> dict[str, Any]:
    if action.status in ACTIVE_STATUSES and _is_expired(action):
        return {
            "status": "cancelled",
            "reply": "O prazo desta ação expirou. Envie uma nova mensagem para recomeçar.",
            "intent": f"create_{action.action_type}",
            "pending_action": None,
            "data": None,
        }
    if action.status == "awaiting_confirmation":
        return {
            "status": "awaiting_confirmation",
            "reply": _preview_text(action.action_type, _payload(action)),
            "intent": f"create_{action.action_type}",
            "pending_action": _to_pending_out(action),
            "data": None,
        }
    if action.status == "awaiting_details":
        payload = _payload(action)
        missing = _transaction_missing(payload) if action.action_type == "transaction" else _investment_missing(payload)
        return {
            "status": "needs_clarification",
            "reply": _question_for_missing(missing),
            "intent": f"create_{action.action_type}",
            "pending_action": _to_pending_out(action),
            "data": None,
        }
    state = "confirmed" if action.status == "confirmed" else "cancelled"
    return {
        "status": state,
        "reply": "Esta mensagem já foi processada anteriormente; não criei outro lançamento.",
        "intent": f"create_{action.action_type}",
        "pending_action": _to_pending_out(action),
        "data": None,
    }


def process_message(
    db: Session,
    user_id: str,
    message: str,
    source_message_id: str | None = None,
) -> dict[str, Any]:
    """Interpreta uma mensagem sem gravar movimentações antes da confirmação explícita."""
    duplicate = _get_existing_by_origin(db, user_id, source_message_id)
    if duplicate:
        return _duplicate_action_response(duplicate)

    active = _active_pending(db, user_id)
    if active and active.status == "awaiting_confirmation" and (_is_affirmative(message) or _is_negative(message)):
        action = confirm_pending if _is_affirmative(message) else cancel_pending
        return action(
            db, user_id, active.id, source_message_id=source_message_id, expected_update=active.updated_at,
        )

    previous_updated_at = active.updated_at if active else None
    context = None
    if active:
        context = json.dumps(
            {
                "action_type": active.action_type,
                "current_fields": _payload(active),
                "original_message": active.original_message,
                "instruction": "Só use este contexto se a mensagem mais recente for complemento ou correção da ação pendente.",
            },
            ensure_ascii=False,
        )

    intent = extract_intent(message, context=context)
    if intent.intent == "query_summary" and intent.confidence >= 0.35:
        return _summary_reply(db, user_id, intent)
    if intent.confidence < 0.35:
        return {
            "status": "unknown",
            "reply": "Não consegui identificar com segurança o que você deseja fazer. Você pode informar uma despesa, receita, investimento ou perguntar sobre seus gastos?",
            "intent": "unknown",
            "pending_action": _to_pending_out(active) if active else None,
            "data": None,
        }

    if intent.intent == "create_transaction":
        action_type = "transaction"
    elif intent.intent == "create_investment":
        action_type = "investment"
    else:
        return {
            "status": "unknown",
            "reply": "Posso ajudar com receitas, despesas, investimentos e consultas do seu resumo financeiro. Tente descrever a movimentação ou sua pergunta de outra forma.",
            "intent": intent.intent,
            "pending_action": _to_pending_out(active) if active else None,
            "data": None,
        }

    if active:
        if active.action_type != action_type:
            return {
                "status": "needs_clarification",
                "reply": "Você já tem uma operação aguardando confirmação. Responda SIM para confirmar, NÃO para cancelar ou conclua essa operação antes de iniciar outra.",
                "intent": intent.intent,
                "pending_action": _to_pending_out(active),
                "data": None,
            }
        payload = _merge_intent_payload(_payload(active), intent)
        original_message = f"{active.original_message}\nComplemento: {message}"
        existing = active
    else:
        payload = _merge_intent_payload({}, intent)
        original_message = message
        existing = None

    if action_type == "transaction":
        # Defaults seguros e determinísticos, depois que os campos essenciais existem.
        if payload.get("kind") == "income":
            payload["expense_nature"] = "eventual"
        if not _transaction_missing(payload):
            payload.setdefault("transaction_date", today_local().isoformat())
            payload.setdefault("expense_nature", "eventual")
            payload.setdefault("installments", 1)
            try:
                validated = TransactionCreate.model_validate(payload)
                payload = validated.model_dump(mode="json")
            except ValidationError as exc:
                # Não persistir um payload inválido nem tentar adivinhar regras de cartão.
                return {
                    "status": "needs_clarification",
                    "reply": "Preciso esclarecer alguns dados antes de preparar esse lançamento. Confira a forma de pagamento e as informações do cartão/parcelas.",
                    "intent": intent.intent,
                    "pending_action": _to_pending_out(active) if active else None,
                    "data": {"validation_errors": exc.errors(include_input=False, include_context=False)},
                }
    else:
        if not _investment_missing(payload):
            payload.setdefault("investment_date", today_local().isoformat())
            try:
                validated = InvestmentCreate.model_validate(payload)
                payload = validated.model_dump(mode="json")
            except ValidationError as exc:
                return {
                    "status": "needs_clarification",
                    "reply": "Preciso esclarecer os dados desse investimento antes de preparar o registro.",
                    "intent": intent.intent,
                    "pending_action": _to_pending_out(active) if active else None,
                    "data": {"validation_errors": exc.errors(include_input=False, include_context=False)},
                }

    _lock_pending_writes(db, user_id)
    duplicate = _get_existing_by_origin(db, user_id, source_message_id)
    if duplicate:
        return _duplicate_action_response(duplicate)
    current = _active_pending(db, user_id)
    if (existing is None) != (current is None) or (
        existing is not None and (current.id != existing.id or current.updated_at != previous_updated_at)
    ):
        raise BusinessRuleError("A ação pendente mudou durante a interpretação. Envie a mensagem novamente.")
    return _new_or_update_pending(db, user_id, action_type, original_message, payload, source_message_id, current)


def list_pending_actions(db: Session, user_id: str) -> list[PendingActionOut]:
    actions = db.scalars(
        select(PendingAction)
        .where(
            PendingAction.user_id == user_id,
            PendingAction.status.in_(ACTIVE_STATUSES),
            PendingAction.expires_at > _utcnow(),
        )
        .order_by(PendingAction.created_at.desc())
        .limit(20)
    )
    return [_to_pending_out(action) for action in actions]


def confirm_pending(
    db: Session, user_id: str, action_id: str, *, source_message_id: str | None = None,
    expected_update: datetime | None = None,
) -> dict[str, Any]:
    try:
        return _confirm_pending(db, user_id, action_id, source_message_id, expected_update)
    except Exception:
        db.rollback()
        raise


def _confirm_pending(
    db: Session, user_id: str, action_id: str, source_message_id: str | None,
    expected_update: datetime | None,
) -> dict[str, Any]:
    _lock_pending_writes(db, user_id)
    duplicate = _get_existing_by_origin(db, user_id, source_message_id)
    if duplicate:
        return _duplicate_action_response(duplicate)
    action = _find_pending(db, user_id, action_id)
    if action.status == "confirmed":
        _record_receipt(db, action, source_message_id)
        db.commit()
        return {
            "status": "confirmed",
            "reply": "Esta operação já foi confirmada anteriormente. Não criei um lançamento duplicado.",
            "intent": f"create_{action.action_type}",
            "pending_action": _to_pending_out(action),
            "data": None,
        }
    if action.status != "awaiting_confirmation":
        raise BusinessRuleError("Esta operação não está aguardando confirmação. Consulte ou envie a mensagem novamente.")
    if expected_update is not None and action.updated_at != expected_update:
        raise BusinessRuleError("A prévia mudou. Revise a operação antes de confirmar.")
    if _is_expired(action):
        action.status = "expired"
        action.processed_at = _utcnow()
        db.commit()
        raise BusinessRuleError("O prazo de confirmação expirou. Envie a movimentação novamente.")

    payload = _payload(action)
    payload["source_message_id"] = f"assistant-pending:{action.id}"
    validated = _validate_action(action.action_type, payload)
    if isinstance(validated, TransactionCreate):
        created, duplicated = transaction_service.stage_transaction(db, user_id, validated)
        detail = f"{len(created)} parcela(s)" if len(created) > 1 else "1 lançamento"
        data = {"transaction_ids": [item.id for item in created], "duplicated": duplicated}
        reply = f"Lançamento registrado com sucesso! ({detail})."
    else:
        investment, duplicated = investment_service.stage_investment(db, user_id, validated)
        data = {"investment_id": investment.id, "duplicated": duplicated}
        reply = "Investimento registrado com sucesso."

    action.status = "confirmed"
    action.processed_at = _utcnow()
    action.updated_at = _utcnow()
    _record_receipt(db, action, source_message_id)
    response = {
        "status": "confirmed",
        "reply": reply,
        "intent": f"create_{action.action_type}",
        "pending_action": _to_pending_out(action),
        "data": data,
    }
    db.commit()
    return response


def cancel_pending(
    db: Session, user_id: str, action_id: str, *, source_message_id: str | None = None,
    expected_update: datetime | None = None,
) -> dict[str, Any]:
    _lock_pending_writes(db, user_id)
    duplicate = _get_existing_by_origin(db, user_id, source_message_id)
    if duplicate:
        return _duplicate_action_response(duplicate)
    action = _find_pending(db, user_id, action_id)
    if action.status == "confirmed":
        raise BusinessRuleError("Esta operação já foi confirmada e registrada; não pode ser cancelada por esta ação.")
    if action.status in ("cancelled", "expired"):
        _record_receipt(db, action, source_message_id)
        db.commit()
        return {
            "status": "cancelled",
            "reply": "Esta operação já está cancelada ou expirada. Nenhum lançamento foi criado.",
            "intent": f"create_{action.action_type}",
            "pending_action": _to_pending_out(action),
            "data": None,
        }
    if expected_update is not None and action.updated_at != expected_update:
        raise BusinessRuleError("A prévia mudou. Revise a operação antes de cancelar.")
    _check_for_legacy_effect(db, action)
    action.status = "cancelled"
    action.processed_at = _utcnow()
    action.updated_at = _utcnow()
    _record_receipt(db, action, source_message_id)
    db.commit()
    db.refresh(action)
    return {
        "status": "cancelled",
        "reply": "Operação cancelada. Nenhuma movimentação foi registrada.",
        "intent": f"create_{action.action_type}",
        "pending_action": _to_pending_out(action),
        "data": None,
    }


def edit_pending_action(
    db: Session, user_id: str, action_id: str, data: PendingActionEdit
) -> PendingActionOut:
    _lock_pending_writes(db, user_id)
    action = _find_pending(db, user_id, action_id)
    if action.status != "awaiting_confirmation":
        raise BusinessRuleError("Somente operações completas aguardando confirmação podem ser editadas.")
    if _is_expired(action):
        action.status = "expired"
        action.processed_at = _utcnow()
        db.commit()
        raise BusinessRuleError("O prazo de confirmação expirou. Envie a movimentação novamente.")

    _check_for_legacy_effect(db, action)
    payload = _payload(action)
    changes = data.model_dump(exclude_unset=True, mode="json")
    if not changes:
        raise BusinessRuleError("Informe pelo menos um campo para editar.")
    payload.update(changes)
    validated = _validate_action(action.action_type, payload)
    action.payload_json = _serialize_payload(validated.model_dump(mode="json"))
    action.updated_at = _utcnow()
    action.expires_at = _utcnow() + PENDING_TTL
    db.commit()
    db.refresh(action)
    return _to_pending_out(action)
