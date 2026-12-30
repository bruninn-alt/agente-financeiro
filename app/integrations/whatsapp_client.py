"""Minimal WhatsApp Cloud API sender using only Python's standard library."""

import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.core.config import settings


class WhatsAppDeliveryError(RuntimeError):
    """The provider rejected a message or could not be reached."""


def send_text_message(to: str, text: str) -> None:
    if not settings.whatsapp_token or not settings.whatsapp_phone_number_id:
        raise WhatsAppDeliveryError("WhatsApp Cloud API não está configurada.")
    if not text or len(text) > 4096:
        raise WhatsAppDeliveryError("A resposta excede o limite aceito pelo WhatsApp.")

    url = (
        f"https://graph.facebook.com/{settings.whatsapp_graph_api_version}/"
        f"{settings.whatsapp_phone_number_id}/messages"
    )
    payload = json.dumps({
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": text},
    }).encode("utf-8")
    request = Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {settings.whatsapp_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=settings.whatsapp_http_timeout_seconds) as response:
            response.read(64_001)
    except HTTPError as exc:
        # Do not include provider body: it can contain account details.
        raise WhatsAppDeliveryError(f"Meta recusou o envio (HTTP {exc.code}).") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise WhatsAppDeliveryError("Falha de rede ao enviar mensagem pela Meta.") from exc
