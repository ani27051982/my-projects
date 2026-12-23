"""NOTAM command line: make the labelled synthetic set and evaluate a backend on it."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from pathlib import Path

import typer

from crewops.common.config import Settings
from crewops.common.paths import project_root

app = typer.Typer(help="CrewOps NOTAM tools", no_args_is_help=True)


def default_data() -> Path:
    return project_root() / "ml" / "data" / "notams-300.jsonl"


def default_results() -> Path:
    return project_root() / "ml" / "results" / "notam-eval.json"


@app.command()
def generate(n: int = typer.Option(300, help="How many NOTAMs"), seed: int = typer.Option(7, help="Random seed"),
             out: Path | None = typer.Option(None, help="JSONL file (default ml/data/notams-300.jsonl)")) -> None:
    """Write n synthetic NOTAMs with gold labels."""
    from crewops.data.notam_gen import generate as make
    from crewops.data.notam_gen import write_jsonl

    path = write_jsonl(make(n, seed), out or default_data())
    typer.echo(f"wrote {n} labelled NOTAMs to {path}")


@app.command("eval")
def evaluate_cmd(data: Path | None = typer.Option(None, help="Labelled JSONL (default ml/data/notams-300.jsonl)"),
                 out: Path | None = typer.Option(None, help="Result JSON (default ml/results/...)")) -> None:
    """Run the configured backend (stand-in by default) over the labelled set and write the scores."""
    from crewops.data.notam_gen import read_jsonl
    from crewops.notam.evaluate import evaluate, write
    from crewops.notam.llm import make_backend

    settings = Settings()
    result = evaluate(read_jsonl(data or default_data()), make_backend(settings), settings.prompt_version,
                      settings.confidence_min)
    path = write(result, out or default_results())
    typer.echo(json.dumps({k: result[k] for k in ("parser", "field_f1", "review_rate")}))
    typer.echo(f"wrote {path}")
