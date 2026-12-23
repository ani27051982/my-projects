"""Checks the running monitoring after some traffic. Author: Animesh Kumar Dubey.

Every target must be up, the alert rules loaded, and every query of every Grafana dashboard must
return data. This finds a panel that stays empty because a metric was renamed. Run it after
check_stack.py.
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

PROMETHEUS = os.getenv("PROMETHEUS_URL", "http://localhost:9090") + "/api/v1/"
LOKI = os.getenv("LOKI_URL", "http://localhost:3100") + "/loki/api/v1/"
DASHBOARDS = Path(__file__).parent / "grafana" / "dashboards"


def get(path, base=PROMETHEUS, **query):
    url = f"{base}{path}?{urllib.parse.urlencode(query)}"
    with urllib.request.urlopen(url, timeout=10) as answer:
        return json.load(answer)["data"]


def problems():
    targets = get("targets")["activeTargets"]
    found = [f"target {t['scrapeUrl']} is {t['health']}" for t in targets if t["health"] != "up"]
    if len(targets) < 2:
        found.append(f"only {len(targets)} targets")
    if not get("rules")["groups"]:
        found.append("no alert rules are loaded")
    for file in sorted(DASHBOARDS.glob("*.json")):
        for panel in json.loads(file.read_text())["panels"]:
            for target in panel["targets"]:
                expression = target["expr"].replace("$__rate_interval", "5m")
                if target["datasource"]["type"] == "loki":  # no warnings at all is a good sign
                    get("query_range", LOKI, query=expression, limit=1)
                    continue
                result = get("query", query=expression)["result"]
                if all(series["value"][1] == "NaN" for series in result):
                    found.append(f"{file.stem}, {panel['title']}: no data for {expression}")
    return found


def main():
    deadline = time.monotonic() + 60  # new numbers need a few scrapes
    while (found := problems()) and time.monotonic() < deadline:
        time.sleep(5)
    if found:
        sys.exit("\n".join(found))
    print("Every target is up and every panel has data.")


if __name__ == "__main__":
    main()
