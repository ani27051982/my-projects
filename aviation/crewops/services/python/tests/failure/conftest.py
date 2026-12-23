# Author: Animesh Kumar Dubey
"""Toxiproxy between the services' clients and Redis, MongoDB and an LLM stand-in server, in Testcontainers.

    client --> Toxiproxy (container) --> redis:6379 / mongo:27017   (one Docker network)
                                     --> host.docker.internal:<port> (the LLM stand-in in this test process)

TOXIPROXY_IMAGE picks the image (default shopify/toxiproxy:2.1.4 from Docker Hub; CI can use
ghcr.io/shopify/toxiproxy:2.13.0). The API used here (proxies, toxics, enable/disable, reset) is the same in
both. No Docker, or an image that cannot be pulled, skips these tests with the reason.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notam"))
from notam_fakes import docker_ok  # noqa: E402

DEFAULT_IMAGE = "shopify/toxiproxy:2.1.4"
API_PORT = 8474
PORTS = {"redis": 8666, "mongo": 8667, "llm": 8668}


class Toxiproxy:
    """The few calls of the Toxiproxy HTTP API these tests need."""

    def __init__(self, api: str, host: str, ports: dict[str, int]) -> None:
        self.http = httpx.Client(base_url=api, timeout=10)
        self.host = host
        self.ports = ports  # proxy name -> port on this machine

    def create(self, name: str, upstream: str) -> None:
        self.http.post(
            "/proxies", json={"name": name, "listen": f"0.0.0.0:{PORTS[name]}", "upstream": upstream, "enabled": True}
        ).raise_for_status()

    def address(self, name: str) -> tuple[str, int]:
        return self.host, self.ports[name]

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.http.post(f"/proxies/{name}", json={"enabled": enabled}).raise_for_status()

    def add_toxic(
        self, proxy: str, toxic: str, kind: str, attributes: dict[str, Any], stream: str = "downstream"
    ) -> None:
        self.http.post(
            f"/proxies/{proxy}/toxics",
            json={"name": toxic, "type": kind, "stream": stream, "toxicity": 1.0, "attributes": attributes},
        ).raise_for_status()

    def remove_toxic(self, proxy: str, toxic: str) -> None:
        self.http.delete(f"/proxies/{proxy}/toxics/{toxic}").raise_for_status()

    def reset(self) -> None:
        """Enable every proxy and remove every toxic."""
        self.http.post("/reset").raise_for_status()


@dataclass
class Rig:
    toxiproxy: Toxiproxy
    llm_requests: list[dict[str, Any]]
    image: str


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


def _llm_stand_in_server() -> tuple[Any, int, list[dict[str, Any]]]:
    """An OpenAI-compatible chat-completions server answering with the rule-based stand-in."""
    import uvicorn
    from fastapi import FastAPI

    from crewops.notam.llm import StandInLlm

    app = FastAPI()
    backend = StandInLlm()
    seen: list[dict[str, Any]] = []

    @app.post("/v1/chat/completions")
    def chat(body: dict) -> dict:
        seen.append(body)
        content = backend.complete(body["messages"], body.get("response_format"))
        message = {"role": "assistant", "content": content}
        return {
            "id": f"chatcmpl-{len(seen)}",
            "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 60},
        }

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, port, seen


def _wait_for_api(url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}/version", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise TimeoutError("Toxiproxy API did not come up")


@pytest.fixture(scope="session")
def rig() -> Iterator[Rig]:
    if not docker_ok():
        pytest.skip("Docker is not available")
    import docker
    from testcontainers.core.container import DockerContainer
    from testcontainers.core.network import Network
    from testcontainers.core.wait_strategies import LogMessageWaitStrategy

    image = os.environ.get("TOXIPROXY_IMAGE", DEFAULT_IMAGE)
    client = docker.from_env()
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        try:
            client.images.pull(image)
        except docker.errors.APIError as exc:
            pytest.skip(f"cannot pull the Toxiproxy image {image}: {exc}")

    network = Network()
    network.create()
    started: list[DockerContainer] = []
    server, llm_port, seen = _llm_stand_in_server()
    try:
        redis = (
            DockerContainer("redis:7-alpine")
            .with_network(network)
            .with_network_aliases("redis")
            .waiting_for(LogMessageWaitStrategy("Ready to accept connections"))
        )
        mongo = (
            DockerContainer("mongo:8")
            .with_network(network)
            .with_network_aliases("mongo")
            .waiting_for(LogMessageWaitStrategy("Waiting for connections"))
        )
        proxy = (
            DockerContainer(image)
            .with_network(network)
            .with_exposed_ports(API_PORT, *PORTS.values())
            .with_kwargs(extra_hosts={"host.docker.internal": "host-gateway"})
        )
        for container in (redis, mongo, proxy):
            container.start()
            started.append(container)
        host = proxy.get_container_host_ip()
        api = f"http://{host}:{proxy.get_exposed_port(API_PORT)}"
        _wait_for_api(api)
        tox = Toxiproxy(api, host, {name: int(proxy.get_exposed_port(port)) for name, port in PORTS.items()})
        tox.create("redis", "redis:6379")
        tox.create("mongo", "mongo:27017")
        tox.create("llm", f"host.docker.internal:{llm_port}")
        yield Rig(tox, seen, image)
    finally:
        server.should_exit = True
        for container in reversed(started):
            container.stop()
        network.remove()


@pytest.fixture
def toxiproxy(rig: Rig) -> Iterator[Toxiproxy]:
    rig.toxiproxy.reset()
    yield rig.toxiproxy
    rig.toxiproxy.reset()
