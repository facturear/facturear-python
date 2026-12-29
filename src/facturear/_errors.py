from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ._types import BatchItem


class FacturearError(Exception):
    """Base de todos los errores del SDK."""

    #: La clave del pedido, si llevaba una. Reintentá con la misma: con otra saldría una segunda factura.
    idempotency_key: str | None = None


class ApiError(FacturearError):
    """La API respondió con un error. `code` es estable: usalo para decidir qué hacer."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        resolution: str | None = None,
        body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        #: Qué conviene hacer, en palabras de la API.
        self.resolution = resolution
        #: La respuesta completa.
        self.body: dict[str, Any] = body or {}
        self.idempotency_key = idempotency_key

    @property
    def details(self) -> Any:
        """Errores de validación, si los hay."""
        return self.body.get("details")


class ConnectionError(FacturearError):
    """No hubo respuesta: se cortó la conexión o se acabó el tiempo. La causa está en `__cause__`."""

    def __init__(self, message: str, idempotency_key: str | None = None) -> None:
        super().__init__(message)
        self.idempotency_key = idempotency_key


class InvoiceRejectedError(FacturearError):
    """ARCA rechazó la factura, o no pasó la validación. Corregila y mandala con una clave nueva."""

    def __init__(self, messages: list[str], batch_id: str, item: BatchItem) -> None:
        super().__init__("; ".join(messages) or "La factura fue rechazada")
        self.messages = messages
        self.batch_id = batch_id
        self.item = item


class BatchTimeoutError(FacturearError):
    """El lote no terminó en el tiempo pedido. La factura todavía puede salir autorizada: seguí el lote
    con `batches.wait(batch_id)` y no la emitas de nuevo con otra clave."""

    def __init__(self, batch_id: str) -> None:
        super().__init__(
            f"El lote {batch_id} no terminó a tiempo. Seguilo con batches.wait(): "
            "la factura todavía puede salir autorizada, no la emitas de nuevo."
        )
        self.batch_id = batch_id


class WebhookSignatureError(FacturearError):
    """La firma del aviso falta, no coincide o es vieja."""
