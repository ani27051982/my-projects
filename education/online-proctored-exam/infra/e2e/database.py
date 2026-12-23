"""Reads MongoDB for the load and failure tests. Author: Animesh Kumar Dubey."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ONE_MEMBER = "mongodb://localhost/?directConnection=true"
THREE_MEMBERS = "mongodb://mongodb,mongodb-2,mongodb-3/?replicaSet=rs0"


def mongo(script, service="mongodb", address=ONE_MEMBER):
    """Run a script in the exam database and return the JSON that it prints."""
    command = ["docker", "compose", "exec", "-T", service, "mongosh", "--quiet", address]
    script = "db = db.getSiblingDB('exam_platform');\n" + script
    shell = subprocess.run(
        [*command, "--eval", script], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return json.loads(shell.stdout)


def stored(exam_id, **where):
    """What MongoDB holds about one exam."""
    script = Path(__file__).with_name("stored.js").read_text()
    return mongo(f"const examId = '{exam_id}';\n{script}", **where)
