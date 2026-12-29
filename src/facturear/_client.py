from __future__ import annotations

import json
import os
import random
import re
import time
import uuid
from decimal import Decimal
from email.message import Message
from http.client import HTTPException
from typing import Any, Iterable, List, Literal, Mapping, NamedTuple, cast
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ._errors import ApiError, BatchTimeoutError, ConnectionError, FacturearError, InvoiceRejectedError
from ._types import (
    Batch,
    BatchItem,
    BatchPage,
    CreateInvoice,
    CreateWebhook,
    EmailSent,
    Invoice,
    InvoicePage,
    Queued,
    QueuedCreditNote,
    RetriedItem,
    UpdateWebhook,
    Webhook,
)

__version__ = "0.1.1"
_MAX_WAIT = 60.0


class Response(NamedTuple):
    status: int
    headers: Message
    data: bytes


class Cae(NamedTuple):
    cae: str
    #: AAAAMMDD
    expires_at: str


class _NoRedirect(HTTPRedirectHandler):
    """Seguir una redirección le mandaría la API key a otro servidor."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class Facturear:
    """Cliente de la API de facture.ar. La clave define el entorno: `test_sk_` prueba, `prod_sk_` emite de verdad.

    `api_key` sale por defecto de la variable de entorno FACTUREAR_API_KEY. `timeout` son los segundos que se
    espera al servidor en cada pedido y `max_retries`, los reintentos ante cortes, 5xx y 429.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = "https://www.facture.ar",
        timeout: float = 30,
        max_retries: int = 3,
    ) -> None:
        key = (os.environ.get("FACTUREAR_API_KEY", "") if api_key is None else api_key).strip()
        if not key:
            raise FacturearError(
                "Falta la API key. Creala en https://www.facture.ar/app/api-keys "
                "y pasala en api_key o en FACTUREAR_API_KEY."
            )
        if not re.fullmatch("[!-~]+", key):
            raise FacturearError("La API key tiene espacios, saltos de línea u otros caracteres inválidos.")
        self._api_key = key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._opener = build_opener(_NoRedirect)
        self.invoices = Invoices(self)
        self.batches = Batches(self)
        self.webhooks = Webhooks(self)

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Any = None,
        idempotency_key: str | None = None,
        accept: str = "application/json",
    ) -> Response:
        """Un pedido a la API, con reintentos. Sirve para operaciones que el SDK todavía no cubre."""
        method = method.upper()
        url = self._base_url + path
        params = {name: _query_value(value) for name, value in (query or {}).items() if value is not None}
        if params:
            url += "?" + urlencode(params)
        headers = {
            "x-api-key": self._api_key,
            "accept": accept,
            "user-agent": f"facturear-python/{__version__}",
        }
        data = None
        if body is not None:
            data = json.dumps(body, default=_json_default, allow_nan=False).encode()
            headers["content-type"] = "application/json"
        if idempotency_key is not None:
            if not re.fullmatch("[ -~]{1,255}", idempotency_key):
                raise FacturearError("La clave de idempotencia tiene que tener entre 1 y 255 caracteres, sin acentos.")
            headers["idempotency-key"] = idempotency_key
        # Un POST sin clave podría repetir la operación: ese no se reintenta ante un corte o un 5xx
        repeatable = method != "POST" or idempotency_key is not None

        attempt = 0
        while True:
            last = attempt >= self._max_retries
            try:
                response = self._send(Request(url, data=data, headers=headers, method=method))
            except (OSError, HTTPException) as cause:
                if last or not repeatable:
                    raise ConnectionError(f"No hubo respuesta de {urlsplit(url).netloc}", idempotency_key) from cause
                time.sleep(_backoff(attempt))
                attempt += 1
                continue
            if 200 <= response.status < 300:
                return response

            problem = _parse_problem(response.data)
            code = str(problem.get("code") or f"http_{response.status}")
            retry_after = _retry_after(response.headers.get("retry-after"))
            retry = (
                (response.status == 429 and retry_after is not None)
                or (response.status == 409 and code == "IDEMPOTENCY_KEY_IN_PROGRESS")
                or (response.status >= 500 and repeatable)
            )
            if last or not retry:
                message = problem.get("detail") or problem.get("message") or problem.get("error")
                raise ApiError(
                    response.status,
                    code,
                    str(message or f"HTTP {response.status}"),
                    resolution=problem.get("resolution"),
                    body=problem,
                    idempotency_key=idempotency_key,
                )
            time.sleep(_backoff(attempt) if retry_after is None else min(retry_after, _MAX_WAIT))
            attempt += 1

    def json(self, method: str, path: str, *, query: Mapping[str, Any] | None = None, body: Any = None) -> Any:
        """Igual que `request`, con la respuesta JSON ya leída."""
        return _decode(self.request(method, path, query=query, body=body))

    def _queue(self, method: str, path: str, body: Any, idempotency_key: str | None) -> Any:
        key = str(uuid.uuid4()) if idempotency_key is None else idempotency_key
        response = self.request(method, path, body=body, idempotency_key=key)
        replayed = response.headers.get("idempotent-replayed") == "true"
        return {**_decode(response, key), "idempotencyKey": key, "replayed": replayed}

    def _send(self, request: Request) -> Response:
        try:
            with self._opener.open(request, timeout=self._timeout) as answer:
                return Response(answer.status, answer.headers, answer.read())
        except HTTPError as error:
            with error:
                return Response(error.code, error.headers, error.read())


class Invoices:
    def __init__(self, client: Facturear) -> None:
        self._client = client

    def create(self, invoice: CreateInvoice, *, idempotency_key: str | None = None) -> Queued:
        """Encola una factura. Responde enseguida, antes que ARCA: el resultado llega al lote o por webhook."""
        return cast(Queued, self._client._queue("POST", "/api/invoices", _without_none(invoice), idempotency_key))

    def create_batch(self, invoices: Iterable[CreateInvoice], *, idempotency_key: str | None = None) -> Queued:
        """Encola de 1 a 500 facturas en un lote. La clave vale para el lote entero."""
        body = _without_none(list(invoices))
        return cast(Queued, self._client._queue("POST", "/api/invoices", body, idempotency_key))

    def create_and_wait(
        self, invoice: CreateInvoice, *, idempotency_key: str | None = None, wait: float = 60, poll: float = 1
    ) -> Invoice:
        """Emite una factura y espera a ARCA hasta `wait` segundos, consultando cada `poll`.

        Devuelve la factura autorizada, o lanza `InvoiceRejectedError` si la rechazó y `BatchTimeoutError` si tarda más.
        """
        return self._client.batches._first_invoice(self.create(invoice, idempotency_key=idempotency_key), wait, poll)

    def list(
        self,
        *,
        page: int | None = None,
        limit: int | None = None,
        status: Literal["success", "error", "processing"] | None = None,
        cuit: str | None = None,
        cuit_id: str | None = None,
        comprobante: str | int | None = None,
        tipo: int | None = None,
        receptor: str | None = None,
        search: str | None = None,
    ) -> InvoicePage:
        """Busca facturas. `limit` va de 1 a 100 y `comprobante` es el número sin el punto de venta."""
        query = {
            "page": page,
            "limit": limit,
            "status": status,
            "cuit": cuit,
            "cuitId": cuit_id,
            "comprobante": comprobante,
            "tipo": tipo,
            "receptor": receptor,
            "search": search,
        }
        return cast(InvoicePage, self._client.json("GET", "/api/invoices", query=query))

    def get(self, id: str) -> Invoice:
        return cast(Invoice, self._client.json("GET", f"/api/invoices/{_segment(id)}"))

    def pdf(self, id: str) -> bytes:
        """El PDF del comprobante."""
        path = f"/api/invoices/{_segment(id)}/pdf"
        return self._client.request("GET", path, query={"download": True}, accept="application/pdf").data

    def xml(self, id: str) -> str:
        """La respuesta de ARCA en XML."""
        return self._client.request("GET", f"/api/invoices/{_segment(id)}/xml", accept="application/xml").data.decode()

    def email(self, id: str, to: str | List[str], message: str | None = None) -> EmailSent:
        """Manda el PDF por mail, a entre 1 y 5 direcciones."""
        body = _without_none({"to": to, "message": message})
        return cast(EmailSent, self._client.json("POST", f"/api/invoices/{_segment(id)}/email", body=body))

    def void(self, id: str, *, idempotency_key: str | None = None) -> QueuedCreditNote:
        """Anula la factura entera con una nota de crédito. En producción no se puede deshacer."""
        path = f"/api/invoices/{_segment(id)}/credit-note"
        return cast(QueuedCreditNote, self._client._queue("POST", path, None, idempotency_key))

    def void_and_wait(
        self, id: str, *, idempotency_key: str | None = None, wait: float = 60, poll: float = 1
    ) -> Invoice:
        """Anula la factura y espera la nota de crédito autorizada."""
        return self._client.batches._first_invoice(self.void(id, idempotency_key=idempotency_key), wait, poll)


class Batches:
    def __init__(self, client: Facturear) -> None:
        self._client = client

    def get(self, id: str) -> Batch:
        return cast(Batch, self._client.json("GET", f"/api/invoices/batches/{_segment(id)}"))

    def list(self, *, page: int | None = None, limit: int | None = None) -> BatchPage:
        return cast(BatchPage, self._client.json("GET", "/api/invoices/batches", query={"page": page, "limit": limit}))

    def add(self, id: str, invoices: Iterable[CreateInvoice], *, idempotency_key: str | None = None) -> Queued:
        """Agrega facturas a un lote que todavía no terminó."""
        path = f"/api/invoices/batches/{_segment(id)}"
        return cast(Queued, self._client._queue("PATCH", path, _without_none(list(invoices)), idempotency_key))

    def retry_item(self, batch_id: str, item_id: str) -> RetriedItem:
        """Vuelve a encolar un ítem en error, con los mismos datos. Hasta 5 veces por ítem."""
        path = f"/api/invoices/batches/{_segment(batch_id)}/items/{_segment(item_id)}/retry"
        return cast(RetriedItem, self._client.json("POST", path))

    def wait(self, id: str, *, wait: float = 60, poll: float = 1) -> Batch:
        """Espera hasta `wait` segundos a que el lote termine, con o sin errores."""
        deadline = time.monotonic() + wait
        while True:
            batch = self.get(id)
            if batch["status"] not in ("pending", "processing"):
                return batch
            left = deadline - time.monotonic()
            if left <= 0:
                raise BatchTimeoutError(id)
            time.sleep(min(poll, left))

    def _first_invoice(self, queued: Queued, wait: float, poll: float) -> Invoice:
        try:
            batch = self.wait(queued["batchId"], wait=wait, poll=poll)
            if not batch["items"]:
                raise FacturearError(f"El lote {batch['id']} no tiene facturas")
            item = batch["items"][0]
            invoice_id = (item["responseBody"] or {}).get("invoiceId")
            if item["status"] != "completed" or not isinstance(invoice_id, str):
                raise InvoiceRejectedError(error_messages_of(item), batch["id"], item)
            return self._client.invoices.get(invoice_id)
        except FacturearError as error:
            # La factura ya está encolada: para no duplicarla hay que reintentar con esta clave
            error.idempotency_key = queued["idempotencyKey"]
            raise


class Webhooks:
    def __init__(self, client: Facturear) -> None:
        self._client = client

    def list(self) -> List[Webhook]:
        return cast(List[Webhook], self._client.json("GET", "/api/webhooks"))

    def create(self, webhook: CreateWebhook) -> Webhook:
        """Necesita una clave de producción. `secret` viene una sola vez: guardalo."""
        return cast(Webhook, self._client.json("POST", "/api/webhooks", body=webhook))

    def update(self, id: str, changes: UpdateWebhook) -> Webhook:
        return cast(Webhook, self._client.json("PUT", f"/api/webhooks/{_segment(id)}", body=changes))

    def delete(self, id: str) -> dict[str, bool]:
        return cast(dict[str, bool], self._client.json("DELETE", f"/api/webhooks/{_segment(id)}"))


def cae_of(invoice: Invoice) -> Cae | None:
    """El CAE y su vencimiento (AAAAMMDD), o None si ARCA no la autorizó."""
    detail = ((invoice.get("feCabResp") or {}).get("FeDetResp") or {}).get("FECAEDetResponse")
    first = (detail[0] if detail else None) if isinstance(detail, list) else detail
    if not first or not first.get("CAE"):
        return None
    return Cae(str(first["CAE"]), str(first.get("CAEFchVto") or ""))


def error_messages_of(item: BatchItem) -> List[str]:
    """Por qué falló un ítem de un lote."""
    response = item.get("responseBody") or {}
    reason = response.get("errorMessages") or response.get("error")
    if not reason:
        return []
    return [
        entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False)
        for entry in (reason if isinstance(reason, list) else [reason])
    ]


def _segment(id: str) -> str:
    return quote(id, safe="")


def _query_value(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _without_none(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _without_none(entry) for key, entry in value.items() if entry is not None}
    if isinstance(value, (list, tuple)):
        return [_without_none(entry) for entry in value]
    return value


def _json_default(value: Any) -> int | float:
    if isinstance(value, Decimal):
        return int(value) if value.is_finite() and value == value.to_integral_value() else float(value)
    raise TypeError(f"{type(value).__name__} no se puede mandar como JSON")


def _backoff(attempt: int) -> float:
    return cast(float, min(0.5 * 2**attempt, 8) * random.uniform(0.75, 1.25))


def _retry_after(value: str | None) -> float | None:
    return float(value) if value and re.fullmatch(r"[0-9]+(\.[0-9]+)?", value.strip()) else None


def _decode(response: Response, idempotency_key: str | None = None) -> Any:
    try:
        return json.loads(response.data)
    except ValueError as cause:
        raise ApiError(
            response.status,
            f"http_{response.status}",
            "La API respondió algo que no es JSON",
            idempotency_key=idempotency_key,
        ) from cause


def _parse_problem(data: bytes) -> dict[str, Any]:
    try:
        body = json.loads(data)
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
