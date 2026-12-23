# Author: Animesh Kumar Dubey
"""Traces and logs against a small collector that keeps what it gets."""

import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from httpx import ASGITransport, AsyncClient
from opentelemetry import trace

from ai_risk import telemetry
from ai_risk.app import create_app
from ai_risk.config import Settings
from tests.conftest import ALL_SIGNALS, session

pytestmark = pytest.mark.unit
PARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


@pytest.fixture
def collector(monkeypatch):
    received: dict[str, bytes] = {}

    class Keep(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received[self.path] = received.get(self.path, b"") + body
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Keep)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_COMPRESSION", "none")
    handlers = logging.getLogger().handlers[:]
    yield received
    logging.getLogger().handlers = handlers
    server.shutdown()


async def test_requests_messages_and_logs_reach_the_collector_as_one_trace(collector):
    app = create_app(Settings())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http,
    ):
        body = {"attempt_id": "a-1", "active_signals": ALL_SIGNALS, "session": session()}
        assert (await http.post("/v1/signals", json=body)).status_code == 200
        await http.get("/health/live")
        with telemetry.message_span("proctor.features.v1", [("traceparent", PARENT.encode())]):
            logging.getLogger("ai_risk.test").warning("a line for the collector")
            [(name, value)] = telemetry.outgoing_headers()
    traces, logs = collector["/v1/traces"], collector["/v1/logs"]
    assert b"/v1/signals" in traces and b"/health/live" not in traces
    assert b"proctor.features.v1 process" in traces
    trace_id = bytes.fromhex(PARENT.split("-")[1])
    assert trace_id in traces and trace_id in logs
    assert b"a line for the collector" in logs and b"exam-ai-risk" in logs
    assert name == "traceparent" and value.decode().split("-")[1] == PARENT.split("-")[1]
    assert b"face_missing" not in traces + logs


def test_without_a_collector_nothing_is_set_up(monkeypatch):
    monkeypatch.setattr(trace, "set_tracer_provider", lambda provider: pytest.fail("not wanted"))
    telemetry.configure(None, {})
    telemetry.shut_down()
