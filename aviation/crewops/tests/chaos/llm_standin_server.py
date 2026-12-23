#!/usr/bin/env python3
"""An OpenAI-compatible chat-completions server for the failure tests (Compose profile `chaos`).

STAND-IN, NOT A LANGUAGE MODEL: it answers with the same deterministic rules as `crewops.notam.llm.StandInLlm`
(NOTAM JSON from regular expressions, briefings from the fixed template). It exists so that the NOTAM and briefing
services take their real HTTP path to an LLM (timeouts, retries, circuit breaker, bulkhead) and Toxiproxy can cut
that path. It runs in the crewops-python image, which has the `crewops` package.

Endpoints: POST /v1/chat/completions, GET /v1/models, GET /health. Port from PORT (default 8000).
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import os
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from crewops.notam.llm import LlmError, StandInLlm

MODEL = os.environ.get("LLM_MODEL", "chaos-standin")
BACKEND = StandInLlm()


class Handler(BaseHTTPRequestHandler):
    server_version = "crewops-llm-standin/1"

    def _send(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802 - http.server's naming
        if self.path == "/health":
            self._send(200, {"status": "UP"})
        elif self.path == "/v1/models":
            self._send(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "crewops"}]})
        else:
            self._send(404, {"error": {"message": f"no route {self.path}"}})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            self._send(404, {"error": {"message": f"no route {self.path}"}})
            return
        try:
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
            messages = request["messages"]
            schema = ((request.get("response_format") or {}).get("json_schema") or {}).get("schema")
            text = BACKEND.complete(messages, schema)
        except (ValueError, KeyError, TypeError) as error:
            self._send(400, {"error": {"message": f"bad request: {error}"}})
            return
        except LlmError as error:
            self._send(422, {"error": {"message": str(error)}})
            return
        self._send(
            200,
            {
                "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": request.get("model", MODEL),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            },
        )

    def log_message(self, fmt: str, *args: Any) -> None:
        # One JSON line per request on stdout, like the services.
        print(json.dumps({"level": "INFO", "logger": "llm-standin", "message": fmt % args}), flush=True)


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    print(json.dumps({"level": "INFO", "logger": "llm-standin", "message": f"listening on {port}"}), flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
