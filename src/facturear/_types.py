"""Tipos de la API REST de facture.ar. La fuente es https://www.facture.ar/openapi.json"""

from __future__ import annotations

from decimal import Decimal
from enum import IntEnum
from typing import Any, Literal, TypedDict

Environment = Literal["production", "homologation"]
Amount = float | Decimal


class InvoiceType(IntEnum):
    """Códigos de ARCA para `invoiceType`."""

    FACTURA_A = 1
    NOTA_DEBITO_A = 2
    NOTA_CREDITO_A = 3
    FACTURA_B = 6
    NOTA_DEBITO_B = 7
    NOTA_CREDITO_B = 8
    FACTURA_C = 11
    NOTA_DEBITO_C = 12
    NOTA_CREDITO_C = 13
    FACTURA_E = 19
    NOTA_DEBITO_E = 20
    NOTA_CREDITO_E = 21


class DocType(IntEnum):
    """Códigos de ARCA para `docTipo`."""

    CUIT = 80
    CUIL = 86
    DNI = 96
    CONSUMIDOR_FINAL = 99


class IvaRate(IntEnum):
    """Códigos de ARCA para `iva[].id`."""

    IVA_0 = 3
    IVA_10_5 = 4
    IVA_21 = 5
    IVA_27 = 6
    IVA_5 = 8
    IVA_2_5 = 9


class InvoiceLine(TypedDict):
    description: str
    quantity: Amount
    unitPrice: Amount
    #: Porcentaje de descuento, de 0 a 100.
    discount: Amount
    #: Porcentaje de IVA. En comprobantes C va 0.
    ivaRate: Amount
    subtotal: Amount


class _ExportRequired(TypedDict):
    #: Código de país de ARCA (212 es Estados Unidos).
    country: int
    #: CUIT país de ARCA.
    countryCuit: int
    clientAddress: str


class ExportData(_ExportRequired, total=False):
    """Datos del cliente del exterior, para la Factura E."""

    #: 1 bienes, 2 servicios, 4 otros.
    kind: Literal[1, 2, 4]
    taxId: str
    #: 1 español, 2 inglés, 3 portugués.
    language: Literal[1, 2, 3]
    paymentDate: str
    paymentTerms: str
    incoterms: str
    incotermsDetail: str
    permit: Literal["S", "N"]
    paidInSameCurrency: bool
    commercialNotes: str


class Iva(TypedDict):
    #: Ver `IvaRate`.
    id: int
    baseImp: Amount
    importe: Amount


class Tributo(TypedDict):
    id: int
    desc: str
    baseImp: Amount
    alic: Amount
    importe: Amount


class Opcional(TypedDict):
    id: str
    valor: str


class Comprador(TypedDict):
    docTipo: int
    docNro: int
    porcentaje: Amount


class PeriodoAsoc(TypedDict):
    fchDesde: str
    fchHasta: str


class Actividad(TypedDict):
    id: int


class _CbteAsocRequired(TypedDict):
    tipo: int
    ptoVta: int
    nro: int


class CbteAsoc(_CbteAsocRequired, total=False):
    cuit: str
    cbteFch: str


class _CreateInvoiceRequired(TypedDict):
    #: Total, con IVA y tributos incluidos.
    impTotal: Amount


class CreateInvoice(_CreateInvoiceRequired, total=False):
    """Una factura para emitir. Solo `impTotal` es obligatorio: el resto sale de la configuración del CUIT."""

    #: CUIT emisor. Si no se manda, se usa el CUIT por defecto de la cuenta.
    cuit: str
    cuitId: str
    description: str
    #: Código de ARCA, ver `DocType`. Por defecto 99, consumidor final.
    docTipo: int
    docNro: int
    #: Condición frente al IVA del receptor: 1 responsable inscripto, 5 consumidor final, 6 monotributo.
    condicionIVAReceptorId: int
    clientName: str
    clientAddress: str
    condicionVenta: Literal[
        "contado", "cuenta_corriente", "tarjeta_debito", "tarjeta_credito", "transferencia", "cheque", "otra"
    ]
    #: Manda el PDF a estos mails cuando ARCA autoriza (hasta 5).
    emailTo: list[str]
    #: Código de ARCA, ver `InvoiceType`.
    invoiceType: int
    ptoVta: int
    #: 1 productos, 2 servicios, 3 los dos.
    concepto: Literal[1, 2, 3]
    #: Fecha del comprobante, AAAAMMDD.
    cbteFch: str
    fchServDesde: str
    fchServHasta: str
    fchVtoPago: str
    #: Moneda, código de ARCA: PES, DOL, 060 (euro).
    monId: str
    monCotiz: Amount
    export: ExportData
    impNeto: Amount
    impIVA: Amount
    impTrib: Amount
    impTotConc: Amount
    impOpEx: Amount
    #: Desglose por alícuota.
    iva: list[Iva]
    tributos: list[Tributo]
    opcionales: list[Opcional]
    compradores: list[Comprador]
    periodoAsoc: PeriodoAsoc
    actividades: list[Actividad]
    items: list[InvoiceLine]
    #: Comprobantes asociados: ARCA los exige en notas de crédito y débito.
    cbtesAsoc: list[CbteAsoc]


class _QueuedRequired(TypedDict):
    status: Literal["processing"]
    batchId: str
    #: La clave con la que se mandó. Guardala: reenviar con la misma no duplica la factura.
    idempotencyKey: str
    #: True si es la respuesta guardada de un pedido anterior con la misma clave.
    replayed: bool


class Queued(_QueuedRequired, total=False):
    batch: bool
    count: int
    message: str


class QueuedCreditNote(Queued):
    #: La factura que se anula, por ejemplo "Factura C 0003-00000012".
    voids: str


class _InvoiceRequired(TypedDict):
    id: str
    environment: Environment
    status: Literal["success", "error", "processing"]
    amount: float


class Invoice(_InvoiceRequired, total=False):
    voucherNumber: int
    ptoVta: int | None
    invoiceType: int | None
    description: str
    errorMessage: str
    #: Lo que se mandó a ARCA.
    feCAEReq: dict[str, Any]
    #: Lo que respondió ARCA. Para el CAE, usá `cae_of`.
    feCabResp: dict[str, Any] | None
    cuit: dict[str, Any]
    #: Id de la nota de crédito que la anuló, si hay una (solo en `invoices.list`).
    voidedBy: str | None
    createdAt: str
    updatedAt: str


class Pagination(TypedDict):
    page: int
    limit: int
    totalCount: int
    totalPages: int
    hasNextPage: bool
    hasPrevPage: bool


class InvoicePage(TypedDict):
    invoices: list[Invoice]
    pagination: Pagination


class EmailSent(TypedDict):
    sent: bool
    to: list[str]


class _BatchItemRequired(TypedDict):
    id: str
    status: Literal["pending", "processing", "completed", "error"]
    order: int
    requestBody: dict[str, Any]
    responseBody: dict[str, Any] | None


class BatchItem(_BatchItemRequired, total=False):
    cuit: dict[str, Any] | None


class _BatchRequired(TypedDict):
    id: str
    status: Literal["pending", "processing", "completed", "completed_with_errors", "error"]
    totalItems: int
    processedItems: int
    successfulItems: int
    failedItems: int
    environment: Environment
    items: list[BatchItem]


class Batch(_BatchRequired, total=False):
    createdAt: str
    updatedAt: str


class BatchPage(TypedDict):
    batches: list[dict[str, Any]]
    pagination: Pagination


class RetriedItem(TypedDict):
    success: bool
    itemId: str
    newStatus: Literal["pending"]
    manualRetryCount: int


WebhookEvent = Literal[
    "invoice.completed",
    "invoice.failed",
    "batch.completed",
    "draft.review_required",
    "dfe.message.received",
    "tax_account.updated",
]


class _CreateWebhookRequired(TypedDict):
    url: str
    events: list[WebhookEvent]


class CreateWebhook(_CreateWebhookRequired, total=False):
    headers: dict[str, str]


class UpdateWebhook(TypedDict, total=False):
    url: str
    events: list[WebhookEvent]
    #: None los borra.
    headers: dict[str, str] | None
    isActive: bool


class _WebhookRequired(TypedDict):
    id: str
    url: str
    events: list[WebhookEvent]
    isActive: bool


class Webhook(_WebhookRequired, total=False):
    headers: dict[str, str] | None
    #: Viene una sola vez, en la respuesta de `webhooks.create`.
    secret: str


class _WebhookPayloadRequired(TypedDict):
    #: El mismo en cada reintento: usalo para no procesar dos veces el mismo evento.
    id: str
    event: WebhookEvent
    environment: Environment
    timestamp: str


class WebhookPayload(_WebhookPayloadRequired, total=False):
    """Lo que llega a tu servidor. Los campos opcionales dependen del evento."""

    invoice: dict[str, Any]
    batch: dict[str, Any]
    cuit: dict[str, Any]
    errorCategory: str | None
    attempts: int
    errors: list[Any]
    observations: list[Any]
