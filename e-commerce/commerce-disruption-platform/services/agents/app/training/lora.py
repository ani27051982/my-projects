# Author: Animesh Kumar Dubey
"""Fine-tune a small open model on reviewed investigations, as a LoRA adapter.

    python -m app.training.lora --output adapters/commerce --min-examples 50

Every closed case whose recommendation an approver accepted, and that went well, becomes one
example: the synthesizer's own prompt, and the answer with the approved option first. Only the
adapter is trained (a few megabytes); the base model stays as it is.

vLLM serves both at once, so they can be compared on the same fixed cases before a switch:

    vllm serve <base> --enable-lora --lora-modules commerce=adapters/commerce
    LLM_MODEL=commerce python -m app.evaluation --model vllm --compare-with <base>

The Helm chart does the same with ``vllm.lora``. Training needs requirements-ml.txt, and a GPU for
any base model of useful size.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from app.graph import SYNTHESIS_SYSTEM_PROMPT, RecommendationDraft, synthesis_prompt
from app.providers import DEFAULT_VLLM_MODEL, system_message

IGNORED = -100  # Tokens with this label do not count in the loss.
QUERY = """
    SELECT request, result, decision, action_type, delay_hours
    FROM commerce.training_example ORDER BY decided_at
"""


def build_examples(rows: Iterable[Sequence[Any]]) -> list[list[dict[str, str]]]:
    """Chats to learn from. A rejected option, or one that went badly, is not worth copying."""
    examples = []
    for request, result, decision, action, delay_hours in rows:
        if decision != "APPROVED" or delay_hours is None or delay_hours >= 24:
            continue
        incident, analysis = json.loads(request), json.loads(result)
        options = [{**item, "simulation": None} for item in analysis["recommendations"]]
        approved = [item for item in options if item["action_type"] == action]
        if not approved:
            continue  # The approver chose something the agents had not proposed.
        others = [item for item in options if item["action_type"] != action]
        answer = RecommendationDraft(
            # The summary of the synthesizer is not kept, so the approved reasoning takes its place.
            summary=approved[0]["rationale"],
            risk_band=analysis["risk_band"],
            recommendations=approved[:1] + others,
        )
        prompt = synthesis_prompt(
            incident, analysis["findings"], analysis["conversation"], analysis["evidence"]
        )
        examples.append(
            [
                {
                    "role": "system",
                    "content": system_message(SYNTHESIS_SYSTEM_PROMPT, RecommendationDraft),
                },
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": answer.model_dump_json()},
            ]
        )
    return examples


def tokenize(tokenizer: Any, chat: list[dict[str, str]], max_tokens: int) -> dict[str, list[int]]:
    """Only the answer is learned. A long prompt loses its start, never the answer its end."""
    prompt = tokenizer.apply_chat_template(
        chat[:-1], tokenize=True, add_generation_prompt=True, return_dict=False
    )
    answer = tokenizer(chat[-1]["content"] + tokenizer.eos_token, add_special_tokens=False)
    answer_ids = answer["input_ids"][:max_tokens]
    room = max_tokens - len(answer_ids)
    prompt = prompt[-room:] if room else []
    return {
        "input_ids": [*prompt, *answer_ids],
        "labels": [IGNORED] * len(prompt) + list(answer_ids),
    }


def train(
    examples: list[list[dict[str, str]]],
    base_model: str,
    output: Path,
    *,
    epochs: int = 3,
    learning_rate: float = 2e-4,
    max_tokens: int = 4_096,
    rank: int = 16,
) -> dict[str, float]:
    """Train an adapter and save it with its tokenizer. Returns the first and the last loss."""
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.manual_seed(7)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(base_model)
    model = AutoModelForCausalLM.from_pretrained(base_model, dtype="auto").to(device)
    settings = LoraConfig(
        task_type="CAUSAL_LM", r=rank, lora_alpha=2 * rank, target_modules="all-linear"
    )
    model = get_peft_model(model, settings)
    model.train()
    optimizer = torch.optim.AdamW(
        (weight for weight in model.parameters() if weight.requires_grad), lr=learning_rate
    )
    rows = [tokenize(tokenizer, chat, max_tokens) for chat in examples]
    losses: list[float] = []
    for _ in range(epochs):
        total = 0.0
        for row in rows:
            batch = {name: torch.tensor([ids], device=device) for name, ids in row.items()}
            loss = model(**batch).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            optimizer.zero_grad()
            total += float(loss.detach())
        losses.append(total / len(rows))
    output.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(output)
    tokenizer.save_pretrained(output)
    return {"first_loss": round(losses[0], 4), "last_loss": round(losses[-1], 4)}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fine-tune an open model on reviewed cases.")
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument("--base-model", default=DEFAULT_VLLM_MODEL)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-examples", type=int, default=50)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--max-tokens", type=int, default=4_096)
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("DATABASE_URL or --database-url is needed")

    import psycopg

    with psycopg.connect(args.database_url) as connection:
        examples = build_examples(connection.execute(QUERY).fetchall())
    if len(examples) < args.min_examples:
        print(f"{len(examples)} usable cases, {args.min_examples} are needed; nothing trained")
        return 3
    losses = train(
        examples, args.base_model, args.output, epochs=args.epochs, max_tokens=args.max_tokens
    )
    print(json.dumps({"examples": len(examples), "adapter": str(args.output), **losses}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
