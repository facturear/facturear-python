# facturear-python

SDK de [facture.ar](https://www.facture.ar) para Python. Emite facturas electrónicas de ARCA (ex AFIP) con CAE: A, B, C, E y M, con sus notas de crédito y débito.

- Sin certificados ni WSAA en tu código: el CUIT se configura una vez en facture.ar.
- No duplica facturas: cada pedido lleva una `Idempotency-Key` y los reintentos usan la misma.
- Tipos completos y ninguna dependencia.
- Las pruebas en homologación son gratis y no tienen límite.

*In English: [below](#in-english).*

## Instalación

Necesita Python 3.10 o más nuevo. Para Python 2.7 y las versiones viejas de Python 3, usá [facturear-python-legacy](https://github.com/facturear/facturear-python-legacy).

```bash
pip install "git+https://github.com/facturear/facturear-python@v0.1.1"
```

Creá una API key en [facture.ar/app/api-keys](https://www.facture.ar/app/api-keys) y guardala en `FACTUREAR_API_KEY`. La clave define el entorno: con `test_sk_` las facturas son de prueba, sin valor fiscal; con `prod_sk_` son comprobantes reales. Emitir en producción por API necesita un [plan pago](https://www.facture.ar/precios).

## Emitir una factura

```python
from facturear import Facturear, cae_of

api = Facturear()  # lee FACTUREAR_API_KEY

factura = api.invoices.create_and_wait({
    "impTotal": 15000,
    "description": "Clase de guitarra",
})

print(factura["voucherNumber"], cae_of(factura).cae)
```

Solo `impTotal` es obligatorio: el tipo de comprobante, el punto de venta y el concepto salen de la configuración de tu CUIT. Los campos tienen los nombres de ARCA y están todos en la [referencia de la API](https://docs.facture.ar/es/api-reference/index).

Una Factura B a un DNI, con el IVA discriminado y envío por mail:

```python
from facturear import DocType, InvoiceType, IvaRate

api.invoices.create_and_wait({
    "invoiceType": InvoiceType.FACTURA_B,
    "docTipo": DocType.DNI,
    "docNro": 30111222,
    "condicionIVAReceptorId": 5,
    "clientName": "Juan Pérez",
    "impNeto": 10000,
    "impIVA": 2100,
    "impTotal": 12100,
    "iva": [{"id": IvaRate.IVA_21, "baseImp": 10000, "importe": 2100}],
    "emailTo": ["cliente@example.com"],
})
```

## Reintentar sin duplicar

El SDK reintenta solo los cortes, los `5xx` y los `429`, siempre con la misma clave. Si tu proceso se puede caer en el medio, usá una clave propia, por ejemplo el número de pedido, y repetí el mismo pedido con ella:

```python
api.invoices.create_and_wait(datos, idempotency_key=f"pedido-{pedido.id}")
```

## Errores

| Error | Qué pasó | Qué hacer |
| --- | --- | --- |
| `InvoiceRejectedError` | ARCA la rechazó. El motivo está en `messages` | Corregila y mandala con una clave nueva |
| `BatchTimeoutError` | ARCA todavía no respondió | Seguí el lote con `api.batches.wait(error.batch_id)`. No la emitas de nuevo: puede salir autorizada |
| `ApiError` | La API no aceptó el pedido: `status`, `code`, `message`, `resolution` | Decidí según `code` |
| `ConnectionError` | No hubo respuesta | Reintentá con `error.idempotency_key` |

## Todo lo que hace

| Método | Para qué |
| --- | --- |
| `invoices.create`, `create_and_wait`, `create_batch` | Emitir una factura o hasta 500 juntas |
| `invoices.list`, `get`, `pdf`, `xml` | Buscar facturas y bajar el PDF o la respuesta de ARCA |
| `invoices.email` | Mandar el PDF por mail |
| `invoices.void`, `void_and_wait` | Anular con una nota de crédito por el total |
| `batches.get`, `list`, `add`, `wait`, `retry_item` | Seguir y completar lotes |
| `webhooks.list`, `create`, `update`, `delete` | Administrar avisos (con clave de producción) |
| `verify_webhook` | Comprobar la firma de un aviso |

## Webhooks

`verify_webhook` necesita el cuerpo tal como llegó, antes de convertirlo de JSON:

```python
import os

from facturear import verify_webhook
from flask import Flask, request

app = Flask(__name__)

@app.post("/webhooks/facturear")
def recibir():
    aviso = verify_webhook(request.get_data(), request.headers.get("Facturear-Signature"), os.environ["FACTUREAR_WEBHOOK_SECRET"])
    if aviso["event"] == "invoice.completed":
        print(aviso["invoice"])
    return "", 200
```

## In English

Python SDK for [facture.ar](https://www.facture.ar): issue Argentine electronic invoices (ARCA, formerly AFIP) and get the CAE, without handling WSAA certificates. Create a free test key at [facture.ar/app/api-keys](https://www.facture.ar/app/api-keys), set `FACTUREAR_API_KEY` and call `api.invoices.create_and_wait({"impTotal": 15000})`. Retries reuse the same `Idempotency-Key`, so a network failure never issues the same invoice twice. Test keys run in ARCA homologation, free and without limits; production keys issue real vouchers.

## Más

- [Otros lenguajes](https://github.com/facturear)
- [Facturar desde Claude, ChatGPT o Cursor (MCP)](https://github.com/facturear/facturear-mcp)
- [Documentación](https://docs.facture.ar) y [OpenAPI](https://www.facture.ar/openapi.json)
- Ayuda: [facture.ar/soporte](https://www.facture.ar/soporte)

## Desarrollo

```bash
python3 tests/mock_server.py &   # imita la API; no emite nada
uv run pytest
```

Licencia MIT.
