#!/usr/bin/env python3
"""Checks deploy/security/scan-exceptions.yaml and writes the Grype config that CI scans with.

Every entry needs id, reason, owner and until (YYYY-MM-DD, at most 90 days ahead). The script fails (exit 1) when
an entry is missing a field, is past its date, or is set too far ahead; otherwise it writes the still-valid entries
as Grype ignore rules, with `fail-on-severity: high` and `only-fixed: true`, to the output file (JSON, which Grype
reads as YAML).

    python3 check_ignores.py [--exceptions scan-exceptions.yaml] [--out /tmp/grype.generated.yaml] [--today 2026-12-23]
    python3 check_ignores.py --self-test

Needs PyYAML (installed on GitHub's Ubuntu runners); --self-test needs nothing else.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
MAX_DAYS = 90
REQUIRED = ("id", "reason", "owner", "until")


def problems_of(entries: list[dict[str, Any]], today: dt.date) -> tuple[list[str], list[dict[str, Any]]]:
    problems: list[str] = []
    valid: list[dict[str, Any]] = []
    for number, entry in enumerate(entries, start=1):
        label = f"entry {number} ({entry.get('id', 'no id')})"
        missing = [field for field in REQUIRED if not str(entry.get(field) or "").strip()]
        if missing:
            problems.append(f"{label}: missing {', '.join(missing)}")
            continue
        try:
            until = dt.date.fromisoformat(str(entry["until"]))
        except ValueError:
            problems.append(f"{label}: until must be YYYY-MM-DD, got {entry['until']!r}")
            continue
        if until < today:
            problems.append(f"{label}: expired on {until} (owner {entry['owner']}); fix it or renew it with a reason")
        elif (until - today).days > MAX_DAYS:
            problems.append(f"{label}: until {until} is more than {MAX_DAYS} days ahead")
        else:
            valid.append(entry)
    return problems, valid


def grype_config(valid: list[dict[str, Any]]) -> dict[str, Any]:
    rules = []
    for entry in valid:
        rule: dict[str, Any] = {
            "vulnerability": entry["id"],
            "reason": f"{entry['reason']} (owner {entry['owner']}, until {entry['until']})",
        }
        if entry.get("fix_state"):
            rule["fix-state"] = entry["fix_state"]
        package = entry.get("package") or {}
        if package:
            rule["package"] = {k: v for k, v in package.items() if k in ("name", "version", "type", "location")}
        rules.append(rule)
    return {"fail-on-severity": "high", "only-fixed": True, "ignore": rules}


def run(exceptions: Path, out: Path, today: dt.date) -> int:
    try:
        import yaml
    except ImportError:
        print("PyYAML is needed: python3 -m pip install pyyaml", file=sys.stderr)
        return 2
    document = yaml.safe_load(exceptions.read_text()) or {}
    entries = document.get("ignore") or []
    if not isinstance(entries, list):
        print("ignore: must be a list", file=sys.stderr)
        return 1
    problems, valid = problems_of(entries, today)
    out.write_text(json.dumps(grype_config(valid), indent=2) + "\n")
    for entry in valid:
        days = (dt.date.fromisoformat(str(entry["until"])) - today).days
        print(f"ignored for {days} more day(s): {entry['id']} (owner {entry['owner']})")
    for problem in problems:
        print(f"::error file={exceptions}::{problem}")
    print(f"{len(valid)} active exception(s), {len(problems)} problem(s); Grype config written to {out}")
    return 1 if problems else 0


def self_test() -> int:
    today = dt.date(2026, 12, 23)
    entries = [
        {"id": "CVE-1", "reason": "r", "owner": "o", "until": "2027-01-31"},
        {"id": "CVE-2", "reason": "r", "owner": "o", "until": "2026-12-01"},
        {"id": "CVE-3", "reason": "r", "until": "2027-01-31"},
        {"id": "CVE-4", "reason": "r", "owner": "o", "until": "2028-01-01"},
        {"id": "CVE-5", "reason": "r", "owner": "o", "until": "soon"},
    ]
    problems, valid = problems_of(entries, today)
    assert [e["id"] for e in valid] == ["CVE-1"], valid
    assert len(problems) == 4 and "expired" in problems[0] and "missing owner" in problems[1], problems
    config = grype_config(valid)
    assert config["only-fixed"] is True and config["ignore"][0]["vulnerability"] == "CVE-1"
    print("self-test passed: expired, missing and too-distant entries are refused; valid ones become Grype rules")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--exceptions", type=Path, default=HERE / "scan-exceptions.yaml")
    parser.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "grype.generated.yaml")
    parser.add_argument("--today", type=dt.date.fromisoformat, default=dt.datetime.now(dt.UTC).date())
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    return self_test() if args.self_test else run(args.exceptions, args.out, args.today)


if __name__ == "__main__":
    sys.exit(main())
