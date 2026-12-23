"""FastAPI app for the recovery-solver service."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from typing import Any

from fastapi import Body, FastAPI, HTTPException
from jsonschema import ValidationError

from crewops.common.bus import envelope
from crewops.common.web import base_app
from crewops.solver.worker import SolveWorker


def create_app(worker: SolveWorker) -> FastAPI:
    app = base_app("recovery-solver", worker.metrics)
    app.state.worker = worker

    @app.post("/solve")
    def solve(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            out = worker.handle(envelope(body))
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        if out is None:
            return {"skipped": True, "reason": "duplicate or another solve holds the cluster lock"}
        return out

    return app
