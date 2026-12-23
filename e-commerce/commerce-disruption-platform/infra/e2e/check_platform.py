#!/usr/bin/env python3
# Author: Animesh Kumar Dubey
"""End-to-end check of the running platform, from the browser's address to the agents and back.

Start it first with the test ports: docker compose -f docker-compose.yml -f docker-compose.test.yml
up -d --build --wait. The check signs in like the console, opens a case, follows an investigation
live, decides and closes the case, uploads a document, sends events through Kafka, and then looks
for the same requests in the traces, metrics and logs. It can be repeated on the same platform.
"""

from __future__ import annotations

import json
import secrets
import time
import urllib.parse
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from platform_client import (
    CONSOLE,
    KEYCLOAK,
    ROOT,
    call,
    check,
    claims,
    investigation_input,
    metric,
    open_case,
    progress,
    send_events,
    sign_in,
    sql,
    wait_for,
)

RUN = secrets.token_hex(4)


def the_front_door() -> None:
    page = call("GET", "/")
    check(page.status == 200 and '<div id="root">' in page.text, "the gateway serves the console")
    policy = page.headers.get("content-security-policy", "")
    check(KEYCLOAK in policy and "default-src 'self'" in policy, "with a content security policy")
    settings = call("GET", "/config.js").text
    check(f'oidcUrl: "{KEYCLOAK}"' in settings, "and the address of the sign-in service")
    check(call("GET", "/api/v1/cases").status == 401, "the API asks for a sign-in")
    forged = sign_in("analyst")[:-8] + "AAAAAAAA"
    check(call("GET", "/api/v1/cases", forged).status == 401, "and refuses a forged token")
    inner = call("POST", "/internal/v1/events/assess", body={})
    check(inner.status in (404, 405), "the agent service cannot be reached from outside")


def signing_in() -> tuple[str, str]:
    analyst, approver = sign_in("analyst"), sign_in("approver")
    for name, token, role in (
        ("analyst", analyst, "OPS_ANALYST"),
        ("approver", approver, "APPROVER"),
    ):
        told = claims(token)
        roles = told["realm_access"]["roles"]
        right = (
            told["tenant_id"] == "demo-retail" and role in roles and "commerce-api" in told["aud"]
        )
        check(right, f"the {name} signed in with a tenant and the role {role}")
        check("agent-caller" not in roles, f"the {name} may not call the agent service")
    return analyst, approver


def one_case(analyst: str, approver: str) -> None:
    summary = f"Supplier 7 is two days late (check {RUN})"
    key = {"Idempotency-Key": f"check-{RUN}"}
    body = {"disruptionType": "supplier_delay", "summary": summary}
    created = call("POST", "/api/v1/cases", analyst, body, key)
    check(created.status == 201 and created["status"] == "OPEN", "the analyst opened a case")
    again = call("POST", "/api/v1/cases", analyst, body, key)
    same = again.status == 200 and again["id"] == created["id"]
    check(same and again.headers["idempotent-replayed"] == "true", "sending it twice made one case")
    changed = call("POST", "/api/v1/cases", analyst, body | {"summary": "Another"}, key)
    check(changed.status == 422, "the same key with other content is refused")
    case = f"/api/v1/cases/{created['id']}"
    page = call("GET", "/api/v1/cases?limit=1", analyst)
    check([x["id"] for x in page.body] == [created["id"]], "the newest case comes first")

    # The investigation runs in the background, and its steps arrive while it runs.
    began = time.monotonic()
    started = call("POST", f"{case}/investigations", analyst, investigation_input())
    took = time.monotonic() - began
    check(started.status == 202, f"the investigation was accepted after {took * 1000:.0f} ms")
    twice = call("POST", f"{case}/investigations", analyst, investigation_input())
    check(twice.status == 409, "a second one has to wait for the first")
    seen, moments, end = [], [], ""
    for event, data in progress(created["id"], started["id"], analyst):
        if event == "step":
            seen.append(json.loads(data))
            moments.append(time.monotonic())
        else:
            end = data
    check(end == "DONE", f"it finished with {end}")
    check([x["seq"] for x in seen] == list(range(1, len(seen) + 1)), f"{len(seen)} steps in order")
    check(moments[-1] - moments[0] > 0.5, "and they arrived one by one, not all at the end")
    stored = call("GET", f"{case}/investigations/{started['id']}", approver)
    result = stored["result"]
    check(stored.status == 200 and result["recommendations"], "the approver can read the result")
    cited = {chunk for item in result["conversation"] for chunk in item["cited_chunk_ids"]}
    known = {item["chunk_id"] for item in result["evidence"]}
    check(cited and cited <= known, "every citation points to a document that was really found")
    check(any(x.get("simulation") for x in result["recommendations"]), "options carry a simulation")

    approval = {
        "decision": "APPROVED",
        "reason": "Checked end to end",
        "actionType": "reroute_inventory",
        "estimatedCost": 9000,
    }
    decide = f"{case}/approvals"
    check(call("POST", decide, analyst, approval).status == 403, "the analyst may not decide")
    blind = call("POST", decide, approver, approval)
    check(
        blind.body.get("code") == "NEWER_INVESTIGATION_EXISTS",
        "nobody decides without the evidence",
    )
    approval["investigationId"] = started["id"]
    refused = call("POST", decide, approver, approval)
    check(refused.status == 422 and refused["violations"], "a cost above the policy is refused")
    decision = call("POST", decide, approver, approval | {"estimatedCost": 1200})
    check(decision.status == 201 and decision["policyVersion"], "the approver decided")
    late = call("POST", f"{case}/investigations", analyst, investigation_input())
    check(late.status == 409, "a decided case is not investigated again")
    outcome = {"stockoutHours": 31.5, "delayHours": 12, "notes": "Transfer came early"}
    check(call("POST", f"{case}/outcome", analyst, outcome).status == 201, "the analyst closed it")
    detail = call("GET", case, analyst)
    closed = detail["status"] == "CLOSED" and detail["outcome"]["delayHours"] == 12
    check(closed and detail["decision"]["decision"] == "APPROVED", "the case tells its whole story")
    learned = sql(
        f"SELECT count(*) FROM training_example WHERE investigation_id = '{started['id']}'"
    )
    check(learned == "1", "and the models can learn from it")


def points(source: str) -> list[dict]:
    must = [{"key": "source_id", "match": {"value": source}}]
    path = "http://localhost:6333/collections/commerce_knowledge_reference/points/scroll"
    found = call("POST", path, body={"filter": {"must": must}, "with_payload": True})
    return [(x["payload"]["version"], x["payload"]["active"]) for x in found["result"]["points"]]


def one_document(analyst: str, approver: str) -> None:
    source = f"check-{RUN}"
    body = {"sourceId": source, "title": "Check policy", "category": "carrier_policy"}
    documents = "/api/v1/knowledge/documents"
    refused = call("POST", documents, approver, body | {"text": "First"})
    check(refused.status == 403, "only editors may upload documents")

    def status(version: int) -> str:
        found = call("GET", documents, analyst).body
        return next(
            x["status"] for x in found if (x["sourceId"], x["version"]) == (source, version)
        )

    for version, text in ((1, "Use carrier A."), (2, "Use carrier B.")):
        saved = call("POST", documents, analyst, body | {"text": text})
        check(saved.status == 202 and saved["version"] == version, f"version {version} was saved")
        wait_for(lambda v=version: status(v) == "ACTIVE", f"version {version} came into use", 60)
    check(status(1) == "REPLACED", "version 1 was replaced")
    check(points(source) == [(2, True)], "and the search index holds only the new text")


def one_event(analyst: str) -> None:
    event = {
        "schemaVersion": 1,
        "eventId": f"check-{RUN}",
        "tenantId": "demo-retail",
        "source": "carrier",
        "disruptionType": "carrier_outage",
        "entityId": "carrier-9",
        "summary": f"Hub closed, urgent (check {RUN})",
        "occurredAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "correlationKey": f"carrier-{RUN}",
    }
    send_events([event, event, event | {"eventId": f"check-{RUN}-2"}, {"schemaVersion": 9}])

    def opened():
        cases = call("GET", "/api/v1/cases", analyst).body
        return [x for x in cases if x["summary"] == event["summary"]]

    case, *others = wait_for(opened, "an event from Kafka opened a case", 60)
    timeline = f"/api/v1/cases/{case['id']}/events"
    wait_for(lambda: len(call("GET", timeline, analyst).body) == 2, "a related event joined it", 30)
    check(not others, "the repeated event did not open another one")
    entry = call("GET", timeline, analyst).body[0]
    triaged = entry["urgency"] in {"urgent", "routine", "informational"}
    check(triaged and isinstance(entry["anomalous"], bool), "with the agent service's triage")


def limits(analyst: str) -> None:
    cases = [open_case(analyst, f"Limit check {RUN} {number}") for number in range(7)]
    codes = [
        call(
            "POST", f"/api/v1/cases/{x['id']}/investigations", analyst, investigation_input()
        ).status
        for x in cases
    ]
    check(set(codes) == {202, 429}, f"too many investigations at once are refused: {codes}")
    ids = ",".join(f"'{x['id']}'" for x in cases)
    busy = f"SELECT count(*) FROM investigation WHERE case_id IN ({ids}) AND finished_at IS NULL"
    wait_for(lambda: sql(busy) == "0", "the accepted ones finished", 180)


def operations() -> None:
    start = datetime.now(UTC) - timedelta(hours=1)
    recent = {
        "query.service_name": "commerce-investigation-worker",
        "query.start_time_min": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "query.start_time_max": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "query.num_traces": 20,
    }
    parts = {"commerce-gateway", "commerce-api", "commerce-investigation-worker"}

    def traced():
        query = urllib.parse.urlencode(recent)
        found = call("GET", f"http://localhost:16686/api/v3/traces?{query}").body.get("result", {})
        services = defaultdict(set)
        for resource in found.get("resourceSpans", []):
            told = {x["key"]: x["value"] for x in resource["resource"]["attributes"]}
            for scope in resource["scopeSpans"]:
                for span in scope["spans"]:
                    services[span["traceId"]].add(told["service.name"]["stringValue"])
        return next((trace for trace, names in services.items() if parts <= names), None)

    trace = wait_for(traced, "one trace leads from the gateway through Kafka to the worker", 90)

    def logged():
        search = urllib.parse.urlencode({"query": f'{{service_name=~".+"}} | trace_id="{trace}"'})
        answer = call("GET", f"http://localhost:3100/loki/api/v1/query_range?{search}")
        return answer.body["data"]["result"] if answer.status == 200 else None

    lines = wait_for(logged, "the log lines carry the same trace id", 60)
    check("eyJ" not in json.dumps(lines), "and no token")
    for name in ("gateway", "api", "agent-service", "investigation-worker", "drift-monitor"):
        wait_for(lambda n=name: metric(f'{{job="commerce-{n}"}}'), f"metrics of {name}", 90)
    for name in (
        "commerce_investigations_total",
        "commerce_model_tokens_total",
        "commerce_outbox_oldest_seconds",
        "commerce_knowledge_oldest_unfinished_seconds",
        "gateway_rate_limiter_up",
        'resilience4j_circuitbreaker_state{name="triage"}',
        "http_server_requests_milliseconds_bucket",
        'gen_ai_client_token_usage_sum{job="ai-gateway"}',
    ):
        wait_for(lambda n=name: metric(n), f"Prometheus has {name}", 90)
    rules = call("GET", "http://localhost:9090/api/v1/rules").body["data"]["groups"]
    broken = [x["name"] for group in rules for x in group["rules"] if x["health"] == "err"]
    check(rules and not broken, "every alert rule can be evaluated")

    # Right after the start Prometheus may still remember a service that had sent nothing yet.
    def nothing_is_down() -> bool:
        answer = call("GET", "http://localhost:9090/api/v1/rules").body["data"]["groups"]
        states = {x["name"]: x["state"] for group in answer for x in group["rules"]}
        return states["ServiceDown"] == "inactive"

    wait_for(nothing_is_down, "and none says that a running service is down", 90)
    folder = ROOT / "infra/observability/grafana/dashboards"
    panels = json.loads((folder / "commerce-platform.json").read_text())["panels"]
    drawn = [t["expr"] for p in panels if p["type"] == "timeseries" for t in p["targets"]]
    # Quality, drift and take-overs have no data on a new platform; the rest has some by now.
    later = ("commerce_evaluation", "commerce_event_drift", "commerce_model_input_drift")
    empty = [x for x in drawn if not any(name in x for name in later)]

    # A rate needs two values of a series, and the first one is only a few seconds old.
    def all_drawn() -> bool:
        empty[:] = [x for x in empty if not metric(x)]
        if empty:
            print(f"   still empty: {empty}", flush=True)
        return not empty

    wait_for(all_drawn, f"the dashboard draws every panel ({len(drawn)} queries)", 150, 15)


def main() -> None:
    the_front_door()
    analyst, approver = signing_in()
    one_case(analyst, approver)
    one_document(analyst, approver)
    one_event(analyst)
    limits(analyst)
    operations()
    print(f"\nThe platform at {CONSOLE} works from end to end.")


if __name__ == "__main__":
    main()
