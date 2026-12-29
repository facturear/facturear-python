"""Corre contra tests/mock_server.py (python3 tests/mock_server.py) o la URL de FACTUREAR_TEST_BASE_URL."""

import os
import threading
import uuid
from contextlib import contextmanager
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from facturear import (
    ApiError,
    BatchTimeoutError,
    ConnectionError,
    DocType,
    Facturear,
    FacturearError,
    InvoiceRejectedError,
    InvoiceType,
    IvaRate,
    WebhookSignatureError,
    cae_of,
    error_messages_of,
    verify_webhook,
)

BASE_URL = os.environ.get("FACTUREAR_TEST_BASE_URL", "http://127.0.0.1:8765")
api = Facturear("test_sk_mock", base_url=BASE_URL)


def test_emite_y_espera_el_cae():
    invoice = api.invoices.create_and_wait({"impTotal": 15000, "description": "Clase de guitarra"}, poll=0.01)
    assert invoice["status"] == "success"
    assert cae_of(invoice) == ("75123456789012", "20270110")
    assert cae_of(invoice).expires_at == "20270110"
    assert cae_of({**invoice, "feCabResp": None}) is None
    assert api.invoices.get(invoice["id"]) == invoice


def test_la_misma_clave_no_duplica_la_factura():
    key = str(uuid.uuid4())
    first = api.invoices.create({"impTotal": 100}, idempotency_key=key)
    second = api.invoices.create({"impTotal": 100}, idempotency_key=key)
    assert second["batchId"] == first["batchId"]
    assert (first["replayed"], second["replayed"], second["idempotencyKey"]) == (False, True, key)
    with pytest.raises(ApiError) as error:
        api.invoices.create({"impTotal": 200}, idempotency_key=key)
    assert (error.value.status, error.value.code, error.value.idempotency_key) == (422, "IDEMPOTENCY_KEY_REUSED", key)


def test_reintenta_un_503_un_429_y_un_corte_sin_duplicar():
    assert api.invoices.create({"impTotal": 1, "description": "flaky"})["replayed"] is False
    assert api.invoices.create({"impTotal": 1, "description": "rate"})["replayed"] is False
    # La primera vez se encoló y se cortó la conexión: el reintento recibe esa misma respuesta
    assert api.invoices.create({"impTotal": 1, "description": "drop"})["replayed"] is True


def test_sin_reintentos_un_corte_avisa_con_la_clave_usada():
    once = Facturear("test_sk_mock", base_url=BASE_URL, max_retries=0)
    key = f"pedido-{uuid.uuid4()}"
    with pytest.raises(ConnectionError) as error:
        once.invoices.create({"impTotal": 1, "description": "drop"}, idempotency_key=key)
    assert error.value.idempotency_key == key
    assert error.value.__cause__ is not None


def test_un_rechazo_de_arca_trae_el_motivo():
    with pytest.raises(InvoiceRejectedError, match="^10016") as error:
        api.invoices.create_and_wait({"impTotal": 1, "description": "reject"}, poll=0.01)
    assert error.value.messages[0].startswith("10016")
    assert error.value.batch_id.startswith("bat_")
    assert error.value.item["status"] == "error"


def test_si_el_lote_no_termina_avisa_cual_es():
    with pytest.raises(BatchTimeoutError, match="no la emitas de nuevo") as error:
        api.invoices.create_and_wait({"impTotal": 1, "description": "stuck"}, wait=0.03, poll=0.01)
    assert error.value.batch_id.startswith("bat_")


def test_los_errores_de_la_api_traen_codigo_y_que_hacer():
    with pytest.raises(ApiError) as error:
        api.invoices.create({"impTotal": 1, "description": "plan"})
    assert (error.value.status, error.value.code) == (403, "PLAN_REQUIRED")
    assert error.value.body["upgradeUrl"] == "https://www.facture.ar/app/planes"
    assert error.value.resolution
    with pytest.raises(ApiError) as error:
        api.invoices.create({"impTotal": 0})
    assert (error.value.status, len(error.value.details)) == (400, 1)
    with pytest.raises(ApiError) as error:
        Facturear("mala", base_url=BASE_URL).invoices.list()
    assert (error.value.status, error.value.code) == (401, "unauthorized")


def test_lotes_crear_agregar_esperar_y_reintentar():
    queued = api.invoices.create_batch([{"impTotal": 10}, {"impTotal": 20, "description": "reject"}])
    api.batches.add(queued["batchId"], [{"impTotal": 30}])
    batch = api.batches.wait(queued["batchId"], poll=0.01)
    assert (batch["status"], batch["successfulItems"], batch["failedItems"]) == ("completed_with_errors", 2, 1)
    failed = next(item for item in batch["items"] if item["status"] == "error")
    assert api.batches.retry_item(batch["id"], failed["id"])["newStatus"] == "pending"
    assert api.batches.wait(batch["id"], poll=0.01)["status"] == "completed"
    assert len(api.batches.list(limit=1)["batches"]) == 1


def test_listar_pdf_xml_mail_y_anular():
    invoice = api.invoices.create_and_wait({"impTotal": 500, "clientName": "Ana Ñandú"}, poll=0.01)
    page = api.invoices.list(receptor="Ñandú", limit=5, status="success")
    assert page["invoices"][0]["id"] == invoice["id"]
    assert page["pagination"]["limit"] == 5
    assert api.invoices.pdf(invoice["id"]).startswith(b"%PDF-")
    assert "FECAESolicitarResponse" in api.invoices.xml(invoice["id"])
    assert api.invoices.email(invoice["id"], ["ana@example.com"])["to"] == ["ana@example.com"]
    assert api.invoices.void_and_wait(invoice["id"], poll=0.01)["invoiceType"] == InvoiceType.NOTA_CREDITO_C
    with pytest.raises(ApiError) as error:
        api.invoices.void(invoice["id"])
    assert error.value.status == 409 and error.value.body["creditNoteId"]


def test_webhooks_administrar():
    hook = {"url": "https://example.com/facturear", "events": ["invoice.completed"]}
    with pytest.raises(ApiError) as error:
        api.webhooks.create(hook)
    assert error.value.code == "TEST_KEY_READ_ONLY"
    production = Facturear("prod_sk_mock", base_url=BASE_URL)
    created = production.webhooks.create(hook)
    assert created["secret"] == "whsec_mock"
    updated = production.webhooks.update(created["id"], {"isActive": False, "headers": None})
    assert (updated["isActive"], updated["headers"]) == (False, None)
    assert created["id"] in [item["id"] for item in production.webhooks.list()]
    assert production.webhooks.delete(created["id"]) == {"success": True}


def test_webhooks_verificar_la_firma():
    body = '{"id":"evt_1","event":"invoice.completed","nota":"ñ"}'
    signature = "t=1700000000,v1=2f31fa4796029b784fe9935a545ef51042e48ecc01c8635cd97ccb195532bbfa"
    now = 1700000100
    assert verify_webhook(body, signature, "whsec_test", now=now)["id"] == "evt_1"
    assert verify_webhook(body.encode(), signature, "whsec_test", now=now)["id"] == "evt_1"
    assert verify_webhook(body, signature.replace("v1=", "v1=00,v1="), "whsec_test", now=now)["id"] == "evt_1"
    assert verify_webhook(body, signature, "whsec_test", tolerance=0)["id"] == "evt_1"
    for args in [(body + " ", signature, "whsec_test"), (body, signature, "whsec_otro"), (body, signature, "")]:
        with pytest.raises(WebhookSignatureError):
            verify_webhook(*args, now=now)
    for late in (1700000301, 1699999699):
        with pytest.raises(WebhookSignatureError):
            verify_webhook(body, signature, "whsec_test", now=late)
    for bad in (None, "", "t=1700000000", "v1=00", "t=x,v1=zz", "t=1700000000,v1=ñ"):
        with pytest.raises(WebhookSignatureError):
            verify_webhook(body, bad, "whsec_test", now=now)


def test_configuracion(monkeypatch):
    monkeypatch.delenv("FACTUREAR_API_KEY", raising=False)
    with pytest.raises(FacturearError, match="https://www.facture.ar/app/api-keys"):
        Facturear()
    monkeypatch.setenv("FACTUREAR_API_KEY", "test_sk_mock\n")
    assert Facturear(base_url=BASE_URL + "/").invoices.list(limit=1)["pagination"]["limit"] == 1
    with pytest.raises(FacturearError) as error:
        Facturear("test_sk_\nmock")
    assert "mock" not in str(error.value)
    # Una clave vacía suele ser una variable sin cargar: mandarla igual dejaría la factura sin protección
    with pytest.raises(FacturearError):
        api.invoices.create({"impTotal": 1}, idempotency_key="")
    with pytest.raises(FacturearError):
        api.invoices.create({"impTotal": 1}, idempotency_key="x" * 256)


def test_motivo_de_un_item_en_error():
    assert error_messages_of({"responseBody": {"errorMessages": "10015: DocNro"}}) == ["10015: DocNro"]
    assert error_messages_of({"responseBody": {"errorMessages": ["a", {"code": 1}]}}) == ["a", '{"code": 1}']
    assert error_messages_of({"responseBody": {"error": "Sin punto de venta"}}) == ["Sin punto de venta"]
    assert error_messages_of({"responseBody": {"errorMessages": [], "error": "a"}}) == ["a"]
    assert error_messages_of({"responseBody": None}) == []


@contextmanager
def servidor(*answers):
    """Un servidor que contesta lo que se le pide, para lo que el mock no cubre."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            received.append((self.command, self.path, self.headers, self.rfile.read(length)))
            status, headers, body = answers[min(len(received), len(answers)) - 1]
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = answer

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", received
    finally:
        server.shutdown()
        server.server_close()


def test_el_pedido_sale_como_lo_espera_la_api():
    with servidor((200, {}, b'{"status":"processing","batchId":"bat_1"}')) as (url, received):
        stub = Facturear("test_sk_mock", base_url=url)
        stub.invoices.create(
            {
                "impTotal": Decimal("12100.10"),
                "impNeto": Decimal("10000.00"),
                "docTipo": DocType.CUIT,
                "docNro": 20301112227,
                "iva": [{"id": IvaRate.IVA_21, "baseImp": 0.1, "importe": 2100}],
                "clientName": None,
            }
        )
        stub.invoices.void("inv/1 ñ")
        stub.invoices.list(status=None, receptor="Ana & Ñ")
    (_, _, headers, body), (method, path, void_headers, _), (_, listed, _, _) = received
    assert body == (
        b'{"impTotal": 12100.1, "impNeto": 10000, "docTipo": 80, "docNro": 20301112227, '
        b'"iva": [{"id": 5, "baseImp": 0.1, "importe": 2100}]}'
    )
    assert headers["content-type"] == "application/json"
    assert headers["user-agent"].startswith("facturear-python/")
    assert uuid.UUID(headers["idempotency-key"]).version == 4
    assert (method, path) == ("POST", "/api/invoices/inv%2F1%20%C3%B1/credit-note")
    assert (void_headers["content-type"], void_headers["content-length"]) == (None, "0")
    assert listed == "/api/invoices?receptor=Ana+%26+%C3%91"


def test_que_se_reintenta_y_que_no():
    def attempts(call, *answer):
        with servidor(answer) as (url, received):
            with pytest.raises(ApiError) as error:
                call(Facturear("test_sk_mock", base_url=url, max_retries=1))
        return error.value.code, len(received)

    # Un mail sin clave de idempotencia se podría mandar dos veces
    assert attempts(lambda stub: stub.invoices.email("inv_1", "ana@example.com"), 502, {}, b"<html>") == ("http_502", 1)
    assert attempts(lambda stub: stub.request("post", "/api/x"), 502, {}, b"<html>") == ("http_502", 1)
    assert attempts(lambda stub: stub.invoices.create({"impTotal": 1}), 502, {}, b"<html>") == ("http_502", 2)
    assert attempts(lambda stub: stub.invoices.list(), 429, {}, b"{}") == ("http_429", 1)
    busy = b'{"code":"IDEMPOTENCY_KEY_IN_PROGRESS"}'
    assert attempts(lambda stub: stub.invoices.create({"impTotal": 1}), 409, {}, busy)[1] == 2
    # Una redirección no se sigue: la API key no sale para otro servidor
    away = {"Location": "http://127.0.0.1:9/"}
    assert attempts(lambda stub: stub.invoices.list(), 302, away, b"") == ("http_302", 1)


def test_un_error_al_esperar_conserva_la_clave():
    queued = (200, {}, b'{"status":"processing","batchId":"bat_1"}')
    with servidor(queued, (500, {}, b"")) as (url, _):
        with pytest.raises(ApiError) as error:
            Facturear("test_sk_mock", base_url=url, max_retries=0).invoices.create_and_wait(
                {"impTotal": 1}, idempotency_key="pedido-2"
            )
    assert (error.value.status, error.value.idempotency_key) == (500, "pedido-2")
    for description, wait in (("reject", 60), ("stuck", 0.03)):
        key = str(uuid.uuid4())
        with pytest.raises(FacturearError) as failure:
            api.invoices.create_and_wait(
                {"impTotal": 1, "description": description}, idempotency_key=key, wait=wait, poll=0.01
            )
        assert failure.value.idempotency_key == key
