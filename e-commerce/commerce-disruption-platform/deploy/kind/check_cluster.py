# Author: Animesh Kumar Dubey
"""Uses the platform in the kind cluster like an analyst does, through two forwarded ports:
the API gateway on localhost:3000 and Keycloak on localhost:8081."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/e2e"))
from platform_client import (
    call,
    check,
    investigation_input,
    open_case,
    progress,
    sign_in,
    wait_for,
)


def main() -> None:
    wait_for(lambda: call("GET", "/").status == 200, "the gateway serves the console", 60)
    check(call("GET", "/api/v1/cases").status == 401, "the API asks for a sign-in")
    analyst = sign_in("analyst")
    case = open_case(analyst, "Opened in Kubernetes")["id"]
    path = f"/api/v1/cases/{case}/investigations"
    started = call("POST", path, analyst, investigation_input())
    check(started.status == 202, "an investigation was accepted")
    steps = list(progress(case, started["id"], analyst))
    check(
        steps[-1] == ("finished", "DONE"),
        f"it finished after {len(steps) - 1} live steps",
    )
    result = call("GET", f"{path}/{started['id']}", analyst)["result"]
    check(
        result["recommendations"] and result["evidence"],
        "with options and their documents",
    )


if __name__ == "__main__":
    main()
