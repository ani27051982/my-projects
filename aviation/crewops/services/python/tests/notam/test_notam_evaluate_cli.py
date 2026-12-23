# Author: Animesh Kumar Dubey
import json

from typer.testing import CliRunner

from crewops.data.notam_gen import generate, read_jsonl, write_jsonl
from crewops.notam import cli
from crewops.notam.evaluate import evaluate, write
from crewops.notam.llm import LlmError, StandInLlm


def test_stand_in_scores_and_is_labelled_as_not_a_model():
    result = evaluate(generate(60, seed=3), StandInLlm())
    assert result["parser"] == "stand-in parser, not a language model"
    assert result["examples"] == 60
    assert set(result["field_accuracy"]) >= {"airport", "runway", "start", "end", "capacity_effect"}
    assert 0 <= result["review_rate"] <= 1
    assert result["field_f1"]["f1"] >= 0.9


def test_a_failing_backend_counts_as_failures():
    class Down:
        model_id = "down-model"

        def complete(self, messages, json_schema=None):
            raise LlmError("down")

    result = evaluate(generate(5), Down())
    assert result["backend_failures"] == 5 and result["review_rate"] == 1.0
    assert result["parser"] == "language model down-model" and result["note"] == ""
    assert result["review_reasons"]["schema"] == 5
    assert evaluate([], StandInLlm())["field_accuracy"]["airport"] == 0.0


def test_cli_generate_and_eval(tmp_path):
    runner = CliRunner()
    data, out = tmp_path / "n.jsonl", tmp_path / "r" / "eval.json"
    r = runner.invoke(cli.app, ["generate", "--n", "20", "--seed", "5", "--out", str(data)])
    assert r.exit_code == 0, r.output
    assert len(read_jsonl(data)) == 20
    r = runner.invoke(cli.app, ["eval", "--data", str(data), "--out", str(out)])
    assert r.exit_code == 0, r.output
    assert json.loads(out.read_text())["examples"] == 20
    assert cli.default_data().name == "notams-300.jsonl"
    assert cli.default_results().name == "notam-eval.json"


def test_write_creates_folders(tmp_path):
    path = write({"a": 1}, tmp_path / "x" / "y.json")
    assert json.loads(path.read_text()) == {"a": 1}
    assert write_jsonl(generate(2), tmp_path / "z" / "n.jsonl").exists()
