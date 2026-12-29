from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from typing import cast

from ._errors import WebhookSignatureError
from ._types import WebhookPayload


def verify_webhook(
    raw_body: str | bytes,
    signature: str | None,
    secret: str,
    *,
    tolerance: float = 300,
    now: float | None = None,
) -> WebhookPayload:
    """Verifica el header `Facturear-Signature` y devuelve el aviso.

    `raw_body` es el cuerpo tal como llegó, antes de cualquier `json.loads`. `tolerance` es la antigüedad
    máxima en segundos: 0 la ignora. `now` es la hora actual en segundos, para pruebas.
    """
    if not secret:
        raise WebhookSignatureError("Falta el secreto de firma (whsec_...)")
    timestamp = None
    received = []
    for part in (signature or "").split(","):
        key, _, value = part.strip().partition("=")
        if key == "t" and re.fullmatch("[0-9]+", value):
            timestamp = value
        elif key == "v1" and value:
            received.append(value.lower())
    if timestamp is None or not received:
        raise WebhookSignatureError("El header Facturear-Signature falta o está mal formado")

    body = raw_body.encode() if isinstance(raw_body, str) else bytes(raw_body)
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest().encode()
    if not any(hmac.compare_digest(value.encode(), expected) for value in received):
        raise WebhookSignatureError("La firma no coincide")

    if tolerance > 0 and abs((time.time() if now is None else now) - int(timestamp)) > tolerance:
        raise WebhookSignatureError("La hora del aviso está fuera de la tolerancia")
    return cast(WebhookPayload, json.loads(body))
