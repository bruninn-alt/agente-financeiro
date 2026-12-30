"""Verified Meta WhatsApp Cloud API webhook."""

import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.integrations.whatsapp_client import WhatsAppDeliveryError, send_text_message
from app.models import MessageEvent, User
from app.schemas.user import UserCreate
from app.services import assistant as assistant_service
from app.services import users as user_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks/whatsapp", tags=["WhatsApp"])
MAX_WEBHOOK_BYTES = 1_048_576
MAX_TEXT_CHARS = 4000
UNREGISTERED_REPLY = "Para criar seu cadastro financeiro, envie CADASTRAR. Usarei seu número de WhatsApp como identificador da conta."
UNSUPPORTED_REPLY = "Por enquanto, consigo processar mensagens de texto. Envie sua mensagem em texto, por favor."
OVERSIZED_TEXT_REPLY = "Sua mensagem passou do limite de 4.000 caracteres. Envie uma versão mais curta."


def _configured() -> None:
    if not all((settings.whatsapp_verify_token, settings.whatsapp_app_secret,
                settings.whatsapp_token, settings.whatsapp_phone_number_id)):
        raise HTTPException(status_code=503, detail="Webhook WhatsApp não configurado.")


@router.get("")
def verify_webhook(
    mode: str | None = Query(default=None, alias="hub.mode"),
    verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    _configured()
    if mode != "subscribe" or not challenge or not verify_token or not hmac.compare_digest(
        verify_token, settings.whatsapp_verify_token
    ):
        raise HTTPException(status_code=403, detail="Verificação do webhook recusada.")
    return Response(content=challenge, media_type="text/plain")


def _verify_signature(raw: bytes, signature: str | None) -> bool:
    if not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(settings.whatsapp_app_secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature[7:])


def _extract_messages(payload: dict) -> list[tuple[str, str, str | None, str]]:
    if payload.get("object") != "whatsapp_business_account":
        raise ValueError("Unsupported webhook object")
    extracted = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") != "messages":
                continue
            value = change.get("value", {})
            metadata = value.get("metadata", {})
            if metadata.get("phone_number_id") != settings.whatsapp_phone_number_id:
                continue
            contacts = {c.get("wa_id"): c.get("profile", {}).get("name")
                        for c in value.get("contacts", []) if isinstance(c, dict)}
            for message in value.get("messages", []):
                if not isinstance(message, dict):
                    continue
                message_id = message.get("id")
                sender = message.get("from")
                if not isinstance(message_id, str) or not 1 <= len(message_id) <= 160:
                    continue
                if not isinstance(sender, str) or not sender.isdigit() or not 10 <= len(sender) <= 15:
                    continue
                body = message.get("text", {}).get("body") if message.get("type") == "text" else None
                text = body.strip() if isinstance(body, str) else ""
                extracted.append((message_id, sender, contacts.get(sender), text))
    return extracted


def _find_or_claim_event(db: Session, message_id: str, sender: str) -> tuple[MessageEvent, bool]:
    event = db.scalar(select(MessageEvent).where(MessageEvent.provider_message_id == message_id))
    if event is not None:
        return event, False
    event = MessageEvent(provider_message_id=message_id, whatsapp_number=sender, status="processing")
    db.add(event)
    try:
        db.commit()
        return event, True
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(MessageEvent).where(MessageEvent.provider_message_id == message_id))
        if existing is None:
            raise
        return existing, False


def _process_one(db: Session, message_id: str, sender: str, display_name: str | None, text: str) -> None:
    event, fresh = _find_or_claim_event(db, message_id, sender)
    if event.status == "sent":
        return
    if not fresh and event.status == "processing":
        received_at = event.received_at
        if received_at.tzinfo is None:
            received_at = received_at.replace(tzinfo=timezone.utc)
        if received_at > datetime.now(timezone.utc) - timedelta(minutes=5):
            # Another delivery is already processing this provider ID.
            return
        # Recover a claim left behind by a process that died mid-request.
        event.status = "failed"
        db.commit()

    if event.reply_text is None:
        try:
            if not text:
                reply = UNSUPPORTED_REPLY
            elif len(text) > MAX_TEXT_CHARS:
                reply = OVERSIZED_TEXT_REPLY
            else:
                recent_count = db.scalar(select(func.count(MessageEvent.id)).where(
                    MessageEvent.whatsapp_number == sender,
                    MessageEvent.received_at >= datetime.now(timezone.utc) - timedelta(minutes=1),
                    MessageEvent.provider_message_id != message_id,
                )) or 0
                if recent_count >= settings.whatsapp_messages_per_minute:
                    reply = "Você enviou várias mensagens em pouco tempo. Aguarde um minuto e tente novamente."
                else:
                    user = db.scalar(select(User).where(User.whatsapp_number == sender))
                    if text.strip().casefold() == "cadastrar":
                        if user is None:
                            user, _created = user_service.get_or_create_user(
                                db, UserCreate(whatsapp_number=sender, display_name=display_name)
                            )
                        reply = (
                            "Cadastro concluído. Seu número está vinculado à sua conta. "
                            "Agora envie uma despesa, receita, investimento ou pergunta financeira."
                        )
                    elif user is None:
                        reply = UNREGISTERED_REPLY
                    else:
                        result = assistant_service.process_message(
                            db, user.id, text, source_message_id=message_id
                        )
                        reply = result["reply"]
            event.reply_text = reply
            event.status = "pending_send"
            db.commit()
        except Exception:
            db.rollback()
            event = db.scalar(select(MessageEvent).where(MessageEvent.provider_message_id == message_id))
            if event is not None:
                event.status = "failed"
                db.commit()
            raise

    try:
        send_text_message(sender, event.reply_text)
    except WhatsAppDeliveryError:
        event.status = "pending_send"
        db.commit()
        raise
    event.status = "sent"
    db.commit()


def _process_with_session(message: tuple[str, str, str | None, str]) -> None:
    with SessionLocal() as db:
        _process_one(db, *message)


@router.post("")
async def receive_webhook(request: Request) -> dict[str, str]:
    _configured()
    content_length = request.headers.get("content-length")
    if content_length and (not content_length.isdigit() or int(content_length) > MAX_WEBHOOK_BYTES):
        raise HTTPException(status_code=413, detail="Webhook excede o tamanho permitido.")
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="Webhook excede o tamanho permitido.")
    raw = bytes(chunks)
    if not _verify_signature(raw, request.headers.get("x-hub-signature-256")):
        raise HTTPException(status_code=401, detail="Assinatura do webhook inválida.")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Expected JSON object")
        messages = _extract_messages(payload)
    except (json.JSONDecodeError, ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=400, detail="Payload do webhook inválido.") from None

    for message_id, sender, display_name, text in messages:
        try:
            await run_in_threadpool(_process_with_session, (message_id, sender, display_name, text))
        except WhatsAppDeliveryError as exc:
            logger.warning("Falha ao entregar resposta WhatsApp para evento %s: %s", message_id, exc)
            raise HTTPException(status_code=503, detail="Não foi possível entregar a resposta.") from None
        except Exception:
            logger.exception("Falha ao processar evento WhatsApp %s", message_id)
            raise HTTPException(status_code=503, detail="Não foi possível processar a mensagem.") from None
    return {"status": "ok"}
