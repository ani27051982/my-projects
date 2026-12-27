# Author: Animesh Kumar Dubey
"""Fails when two services build the same image tag in different ways: the last build would win.

docker compose --profile '*' config --format json | python3 infra/scan/check_images.py
"""

from __future__ import annotations

import json
import sys


def problems(services: dict) -> list[str]:
    builds: dict[str, dict] = {}
    for name, service in services.items():
        if "image" in service and "build" in service:
            builds.setdefault(service["image"], {})[name] = service["build"]
    return [
        f"{image} is built in different ways by {', '.join(sorted(by))}"
        for image, by in builds.items()
        if len({json.dumps(build, sort_keys=True) for build in by.values()}) > 1
    ]


if __name__ == "__main__":
    result = problems(json.load(sys.stdin)["services"])
    print("\n".join(result) or "Every image tag has one build.")
    raise SystemExit(1 if result else 0)
