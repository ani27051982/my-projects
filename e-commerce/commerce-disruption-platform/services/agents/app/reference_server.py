# Author: Animesh Kumar Dubey
"""A stand-in model provider that speaks the OpenAI protocol, for running without a model key.

It answers with the scripted reference model of the evaluation suite. The answers follow the
workflow's rules and cite real evidence, but nobody thought about them: use it to try the platform
and to test it, never to judge a real disruption.

``POST /control/{model}`` makes one model fail or answer slowly, which the failure tests use:
``{"status": 503}``, ``{"delay_seconds": 20}``, or ``{}`` to make it well again.

Run with:  python -m app.reference_server
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections import Counter
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.evaluation import HashingEmbedder, ReferenceModel
from app.graph import RecommendationDraft, ReviewResult, SpecialistTurn, SupervisorDecision

ANSWERS = {
    kind.__name__: kind
    for kind in (SupervisorDecision, SpecialistTurn, ReviewResult, RecommendationDraft)
}


class Behaviour(BaseModel):
    status: int = Field(default=200, ge=200, le=599)
    delay_seconds: float = Field(default=0.0, ge=0, le=120)


class ChatRequest(BaseModel):
    model: str
    messages: list[dict[str, Any]] = Field(min_length=2)


class EmbeddingRequest(BaseModel):
    model: str
    input: str | list[str]


def create_app(delay_seconds: float = 0.0, dimension: int = 1536) -> FastAPI:
    app = FastAPI(title="Reference model provider")
    model = ReferenceModel()
    embedder = HashingEmbedder(dimension)
    behaviour: dict[str, Behaviour] = {}
    calls: Counter[str] = Counter()

    async def act_as_told(name: str) -> None:
        calls[name] += 1
        told = behaviour.get(name, Behaviour(delay_seconds=delay_seconds))
        await asyncio.sleep(told.delay_seconds)
        if told.status != 200:
            raise HTTPException(told.status, "told to fail")

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/calls")
    def count() -> dict[str, int]:
        return dict(calls)

    @app.post("/control/{name}")
    def control(name: str, body: Behaviour) -> dict[str, str]:
        behaviour[name] = body
        return {"status": "set"}

    @app.post("/v1/chat/completions")
    async def chat(body: ChatRequest) -> dict[str, Any]:
        await act_as_told(body.model)
        system, user = (str(item["content"]) for item in body.messages[:2])
        # The prompt ends with the JSON schema of the wanted answer, which carries its name.
        kind = re.findall(r'"title": "(\w+)", "type": "object"}$', system)
        if not kind or kind[0] not in ANSWERS:
            raise HTTPException(400, "This stand-in only knows the prompts of the agents")
        text = model.generate(system, user, ANSWERS[kind[0]]).model_dump_json()
        used = {"prompt_tokens": len(system + user) // 4, "completion_tokens": len(text) // 4}
        return {
            "id": f"reference-{calls.total()}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body.model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }
            ],
            "usage": used | {"total_tokens": sum(used.values())},
        }

    @app.post("/v1/embeddings")
    async def embeddings(body: EmbeddingRequest) -> dict[str, Any]:
        await act_as_told(body.model)
        texts = [body.input] if isinstance(body.input, str) else body.input
        tokens = sum(len(text) for text in texts) // 4
        return {
            "object": "list",
            "model": body.model,
            "data": [
                {"object": "embedding", "index": index, "embedding": embedder.embed(text)}
                for index, text in enumerate(texts)
            ],
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }

    return app


def main() -> None:
    app = create_app(
        float(os.getenv("REFERENCE_DELAY_SECONDS", "0")),
        int(os.getenv("EMBEDDING_DIMENSION", "1536")),
    )
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")), log_level="warning")


if __name__ == "__main__":
    main()
