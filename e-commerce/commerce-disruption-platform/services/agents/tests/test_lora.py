# Author: Animesh Kumar Dubey
"""The fine-tuning pipeline, end to end, on a model small enough to train in seconds."""

import json
import runpy
import sys

import pytest
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import AutoModelForCausalLM, LlamaConfig, LlamaForCausalLM
from transformers import PreTrainedTokenizerFast as FastTokenizer

import app.training.lora as lora
from app.graph import RecommendationDraft

TEMPLATE = (
    "{% for m in messages %}<|{{ m.role }}|>{{ m.content }}\n{% endfor %}"
    "{% if add_generation_prompt %}<|assistant|>{% endif %}"
)


def option(action, rationale="Cited policy allows it."):
    return {
        "action_type": action,
        "rationale": rationale,
        "expected_benefit": "Fewer late orders.",
        "estimated_cost": "Low.",
        "cited_chunk_ids": ["c1"],
        "simulation": None,
    }


def row(decision="APPROVED", action="split_shipment", delay=3.0, options=("reroute_inventory",)):
    result = {
        "risk_band": "high",
        "findings": [{"agent": "inventory"}],
        "evidence": [{"chunk_id": "c1", "excerpt": "Split orders when needed."}],
        "conversation": [
            {
                "id": "plan-0",
                "round": 0,
                "sender": "supervisor",
                "recipient": "all",
                "kind": "plan",
                "content": "Briefing.",
                "in_reply_to": None,
            }
        ],
        "recommendations": [option(name) for name in (*options, "split_shipment")],
    }
    return (json.dumps({"event_id": "e1"}), json.dumps(result), decision, action, delay)


def test_only_approved_advice_that_worked_is_copied():
    rows = [
        row(),
        row(decision="REJECTED"),
        row(delay=None),
        row(delay=30.0),
        row(action="substitute_sku"),
    ]
    (chat,) = lora.build_examples(rows)
    assert [item["role"] for item in chat] == ["system", "user", "assistant"]
    assert "JSON Schema" in chat[0]["content"]
    assert "Split orders when needed." in chat[1]["content"]
    answer = RecommendationDraft.model_validate_json(chat[2]["content"])
    actions = [item.action_type for item in answer.recommendations]
    assert actions == ["split_shipment", "reroute_inventory"]  # The approved one comes first.


@pytest.fixture(scope="module")
def tiny_model(tmp_path_factory):
    """A random two-layer Llama that knows the 256 bytes, saved like a downloaded model."""
    path = tmp_path_factory.mktemp("tiny")
    alphabet = sorted(pre_tokenizers.ByteLevel.alphabet())
    vocabulary = {token: number for number, token in enumerate(["<pad>", "</s>", *alphabet])}
    inner = Tokenizer(models.BPE(vocab=vocabulary, merges=[]))
    inner.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tokenizer = FastTokenizer(tokenizer_object=inner, eos_token="</s>", pad_token="<pad>")
    tokenizer.chat_template = TEMPLATE
    tokenizer.save_pretrained(path)
    config = LlamaConfig(
        vocab_size=len(vocabulary),
        hidden_size=32,
        intermediate_size=64,
        num_hidden_layers=2,
        num_attention_heads=4,
        num_key_value_heads=4,
        max_position_embeddings=512,
        bos_token_id=None,
        eos_token_id=1,
        pad_token_id=0,
    )
    LlamaForCausalLM(config).save_pretrained(path)
    return path


def test_only_the_answer_is_learned(tiny_model):
    tokenizer = FastTokenizer.from_pretrained(tiny_model)
    chat = [{"role": "user", "content": "abc" * 50}, {"role": "assistant", "content": "yes"}]
    found = lora.tokenize(tokenizer, chat, 40)
    assert len(found["input_ids"]) == len(found["labels"]) == 40
    assert found["labels"][:-4] == [lora.IGNORED] * 36
    assert tokenizer.convert_ids_to_tokens(found["labels"][-4:]) == ["y", "e", "s", "</s>"]
    assert lora.tokenize(tokenizer, chat, 2)["labels"][0] != lora.IGNORED  # No room for a prompt.


class Connection:
    rows: list = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def execute(self, query):
        assert "commerce.training_example" in query
        return self

    def fetchall(self):
        return self.rows


def test_training_writes_an_adapter_and_leaves_the_base_model_alone(
    tiny_model, tmp_path, monkeypatch, capsys
):
    from peft import PeftModel

    monkeypatch.setattr("psycopg.connect", lambda url: Connection())
    monkeypatch.setattr(Connection, "rows", [row(), row(options=())])
    output = tmp_path / "adapter"
    arguments = ["--database-url", "postgresql://unit/db", "--base-model", str(tiny_model)]
    arguments += ["--output", str(output), "--max-tokens", "256", "--epochs", "4"]
    assert lora.main(arguments) == 3
    assert "2 usable cases, 50 are needed" in capsys.readouterr().out
    assert not output.exists()

    before = (tiny_model / "model.safetensors").read_bytes()
    monkeypatch.setattr(sys, "argv", ["lora", *arguments, "--min-examples", "2"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module("app.training.lora", run_name="__main__")
    assert done.value.code == 0
    report = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert report["examples"] == 2 and report["last_loss"] < report["first_loss"]
    assert (tiny_model / "model.safetensors").read_bytes() == before
    base = AutoModelForCausalLM.from_pretrained(tiny_model)
    assert PeftModel.from_pretrained(base, output).peft_config["default"].r == 16


def test_a_database_is_needed(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        lora.main(["--output", str(tmp_path)])
    assert "DATABASE_URL" in capsys.readouterr().err
