# Author: Animesh Kumar Dubey
"""Failure tests on the running platform: break one thing, watch what callers and operators get.

Start the platform with docker-compose.yml, docker-compose.test.yml and docker-compose.faults.yml.
After every failure the same must be true: callers got a planned answer, every payout came to an
end, nobody was paid twice, every event arrived, and the right alert reached the mailbox.
Uses only the standard library.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "e2e"))
from check_stack import GOOD_ACCOUNT, call, check, partner_ledger, payout, wait_for

TOXIPROXY = "http://localhost:8474"
FINAL = ("COMPLETED", "FAILED", "REJECTED")
# Why a payment did not leave: no connection, an open breaker, or a full bulkhead.
NEVER_SENT = (
    "Partner unavailable: no connection",
    "Partner paused after repeated failures",
    "Partner busy: too many payments in flight",
)


def toxiproxy(method, path, body=None):
    request = urllib.request.Request(f"{TOXIPROXY}{path}", method=method)
    # Toxiproxy refuses callers that look like a browser.
    request.add_header("User-Agent", "corridor-fault-tests")
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(request, data=data, timeout=10) as answer:
        return answer.status


class Broken:
    """One connection that is cut, or that swallows every answer, until the block ends."""

    def __init__(self, name, silent=False):
        self.name, self.silent = name, silent

    def __enter__(self):
        if self.silent:
            toxic = {
                "name": "silence",
                "type": "timeout",
                "stream": "downstream",
                "attributes": {"timeout": 0},
            }
            toxiproxy("POST", f"/proxies/{self.name}/toxics", toxic)
        else:
            toxiproxy("POST", f"/proxies/{self.name}", {"enabled": False})
        print(f"\n-- {self.name} {'does not answer' if self.silent else 'is cut'}")

    def __exit__(self, *exc):
        if self.silent:
            toxiproxy("DELETE", f"/proxies/{self.name}/toxics/silence")
        else:
            toxiproxy("POST", f"/proxies/{self.name}", {"enabled": True})
        print(f"-- {self.name} is back")


class Platform:
    def __init__(self, args):
        self.a = args
        self.sent: list[str] = []

    def pay(self, account=GOOD_ACCOUNT, amount=500):
        """Send one payout; returns status, body and the time the answer took in ms."""
        started = time.perf_counter()
        (status, body), *_ = payout(self.a.api, self.a.key, account, amount)
        took = (time.perf_counter() - started) * 1000
        if status in (200, 201, 202):
            self.sent.append(body["id"])
        return status, body, took

    def burst(self, count=60):
        """Many payouts at the same moment; returns the status codes."""
        codes = []
        callers = [
            threading.Thread(target=lambda: codes.append(self.pay()[0])) for _ in range(count)
        ]
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join()
        return codes

    def read(self, payout_id):
        path = f"{self.a.api}/api/v1/payouts/{payout_id}"
        status, body = call("GET", path, headers={"X-Api-Key": self.a.key})
        return body if status == 200 else {"status": f"HTTP {status}", "attempts": []}

    def sql(self, query):
        command = [
            "docker",
            "exec",
            self.a.postgres,
            "psql",
            "-U",
            "corridor",
            "-d",
            "corridor",
        ]
        done = subprocess.run([*command, "-Atc", query], capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def firing_since(self, alert, moment):
        """Whether the alert started after ``moment`` and the operators' newest mail says so.

        Alertmanager does not send the same news twice: an alert that comes back before its
        "resolved" mail went out stays "firing" in the mailbox, which is what they need to know.
        """
        _, alerts = call("GET", f"{self.a.alerts}/api/v2/alerts?active=true")
        active = [
            x
            for x in alerts
            if x["labels"]["alertname"] == alert
            and datetime.fromisoformat(x["startsAt"]).timestamp() >= moment
        ]
        _, box = call("GET", f"{self.a.mail}/api/v1/messages?limit=500")  # newest first
        news = [m["Subject"] for m in box["messages"] if alert in m["Subject"]]
        return bool(active and news) and "FIRING" in news[0]

    def recovered(self):
        """No breaker is open. One that is half open closes when its route is used again."""
        self.pay()
        with urllib.request.urlopen(f"{self.a.metrics}", timeout=10) as answer:
            lines = answer.read().decode().splitlines()
        states = [x for x in lines if x.startswith("resilience4j_circuitbreaker_state{")]
        return all(x.endswith(" 0.0") for x in states if 'state="open"' in x)

    def quiet(self):
        _, alerts = call("GET", f"{self.a.alerts}/api/v2/alerts?active=true")
        return not alerts

    def expect_alert(self, alert, before, seconds=150, traffic=False):
        def mailed():
            if traffic:  # a breaker without calls has nothing to report
                self.pay()
            return self.firing_since(alert, before)

        wait_for(mailed, f"alert {alert} was mailed", seconds)
        check(True, f"alert {alert} was mailed")

    def all_finished(self, seconds=300):
        ids = ",".join(f"'{i}'" for i in self.sent)
        states = ",".join(f"'{s}'" for s in FINAL)
        query = (
            f"SELECT count(*) FROM payouts.payout WHERE id IN ({ids}) AND status NOT IN ({states})"
        )
        wait_for(lambda: self.sql(query) == "0", "every payout came to an end", seconds)
        check(True, f"all {len(self.sent)} payouts so far came to an end")
        check(partner_ledger(self.a)["payouts_paid_twice"] == [], "nobody was paid twice")


def silent_partners(p):
    for _ in range(10):  # open connections, so that payments do leave and only the answers are lost
        p.pay()
    before = time.time()
    with Broken("partners", silent=True):
        status, first, took = p.pay()
        check(status == 202 and took < 4500, f"202 after {took:.0f} ms instead of a guess")
        answers = [p.pay() for _ in range(24)]
        waiting = sum(1 for status, *_ in answers if status == 202)
        refused = sum(
            1 for status, body, _ in answers if status == 201 and body["status"] == "FAILED"
        )
        check(
            waiting + refused == 24,
            f"{waiting} callers got 202, {refused} a clear refusal",
        )
        time.sleep(12)
        payouts = [p.read(body["id"]) for body in (first, *(body for _, body, _ in answers))]
        # Another partner may only be asked when the payment provably never left.
        wrong = [
            (attempt["status"], attempt["reasonText"])
            for item in payouts
            for attempt in item["attempts"][:-1]
            if attempt["reasonText"] not in NEVER_SENT
        ]
        check(not wrong, f"nobody else was asked while a sent payment had no answer {wrong or ''}")
        unclear = sum(item["status"] in ("CHECKING", "HELD") for item in payouts)
        check(unclear > 0, f"{unclear} payouts wait for their partner's answer")
        p.expect_alert("PartnerBreakerOpen", before, 420)
    p.all_finished()
    check(len(p.read(first["id"])["attempts"]) >= 1, "the partner's own answer settled it")


def killed_in_the_middle(p):
    print("\n-- the payout API is killed right after it sent a payment")
    before = time.time()
    answers = []
    caller = threading.Thread(target=lambda: answers.append(p.pay("TEST-SILENT-9")))
    caller.start()
    query = "SELECT count(*) FROM payouts.attempt WHERE status = 'SENT'"
    deadline = time.time() + 10
    while time.time() < deadline and p.sql(query) == "0":
        time.sleep(0.05)
    subprocess.run(
        ["docker", "kill", "-s", "KILL", p.a.payout_api],
        check=True,
        capture_output=True,
    )
    caller.join()
    check(
        answers[0][0] in (502, 503),
        f"the caller was told to repeat it ({answers[0][0]})",
    )
    newest = "SELECT id FROM payouts.payout ORDER BY created_at DESC LIMIT 1"
    payout_id = p.sql(newest)
    p.expect_alert("ServiceDown", before, 120)
    subprocess.run(["docker", "start", p.a.payout_api], check=True, capture_output=True)
    state = f"SELECT status FROM payouts.payout WHERE id = '{payout_id}'"
    wait_for(lambda: p.sql(state) in FINAL, "the payout finished after the restart", 240)
    attempts = f"SELECT count(*) FROM payouts.attempt WHERE payout_id = '{payout_id}'"
    check(
        p.sql(state) == "COMPLETED" and p.sql(attempts) == "1",
        "it finished with one payment",
    )
    wait_for(lambda: p.pay()[0] in (201, 202), "the platform serves again", 90)
    p.all_finished()


def policy_down(p):
    normal = statistics.median(p.pay()[2] for _ in range(10))
    before = time.time()
    with Broken("policy"):
        for _ in range(25):
            status, body, _ = p.pay()
            if status not in (201, 202):
                check(False, f"payouts go on without the model, got {status}")
            time.sleep(0.12)
        times = []
        for _ in range(10):
            _, body, took = p.pay()
            times.append(took)
            time.sleep(0.12)
        check(
            body["decisions"][0]["mode"] == "fallback",
            "the static rule chooses the route",
        )
        now = statistics.median(times)
        check(
            now < normal + 100,
            f"and costs no time: {now:.0f} ms, {normal:.0f} ms before",
        )
        p.expect_alert("PolicyBreakerOpen", before, 420, traffic=True)
    wait_for(
        lambda: p.pay()[1]["decisions"][0]["mode"] == "bandit",
        "the model is used again",
        90,
    )
    check(True, "the model is used again")


def kafka_cut(p):
    before = time.time()
    first = len(p.sent)
    with Broken("kafka"):
        cut_at = time.time()
        for _ in range(30):
            status, *_ = p.pay()
            if status not in (201, 202):
                check(False, f"payouts go on without Kafka, got {status}")
            time.sleep(0.15)
        check(True, "30 payouts were served without Kafka")
        pending = "status = 'PENDING' AND channel = 'KAFKA'"
        waiting = f"SELECT count(*) FROM payouts.outbox_event WHERE {pending}"
        check(int(p.sql(waiting)) >= 30, "their events wait in the outbox")
        p.expect_alert("OutboxNotDraining", before, 420)
        time.sleep(max(0, 120 - (time.time() - cut_at)))
    wait_for(lambda: p.sql(waiting) == "0", "the outbox emptied", 180)
    ids = ",".join(f"'{i}'" for i in p.sent[first:])

    def arrived():
        request = urllib.request.Request(
            p.a.clickhouse,
            data=f"SELECT count() FROM corridor.payouts FINAL WHERE payoutId IN ({ids})".encode(),
        )
        request.add_header("X-ClickHouse-User", "default")
        request.add_header("X-ClickHouse-Key", "clickhouse-local-only")
        with urllib.request.urlopen(request, timeout=10) as answer:
            return int(answer.read()) == len(p.sent) - first

    wait_for(arrived, "every event reached ClickHouse once", 90)
    check(True, f"all {len(p.sent) - first} payout events arrived afterwards, once")


def redis_cut(p):
    before = time.time()
    with Broken("redis"):
        codes = {p.pay()[0] for _ in range(30)}
        check(codes <= {201, 202}, f"requests pass without rate limits ({codes})")
        p.expect_alert("RateLimitsOff", before, 420)
    wait_for(lambda: 429 in p.burst(), "limits are back", 60)
    check(True, "limits are back")


def database_cut(p):
    status, body, _ = p.pay("TEST-SILENT-7")
    check(status == 202, "a payout is under way")
    before = time.time()
    with Broken("postgres"):
        status, *_ = p.pay()
        check(status >= 500, f"without the database nothing is promised ({status})")
        p.burst(10)
        p.expect_alert("PayoutApiErrors", before, traffic=True)
    wait_for(lambda: p.pay()[0] in (201, 202), "payouts work again", 90)
    wait_for(lambda: p.read(body["id"])["status"] == "COMPLETED", "it finished", 240)
    check(
        len(p.read(body["id"])["attempts"]) == 1,
        "the payout under way finished, paid once",
    )
    p.all_finished()


SCENARIOS = {
    "policy": policy_down,
    "silent": silent_partners,
    "killed": killed_in_the_middle,
    "database": database_cut,
    "redis": redis_cut,
    "kafka": kafka_cut,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8088")
    parser.add_argument("--partners", default="https://localhost:8090")
    parser.add_argument("--clickhouse", default="http://localhost:8123")
    parser.add_argument("--mail", default="http://localhost:8025")
    parser.add_argument("--alerts", default="http://localhost:9093")
    parser.add_argument("--metrics", default="http://localhost:8080/actuator/prometheus")
    parser.add_argument("--certs", required=True)
    parser.add_argument("--key", default="local-demo-key")
    parser.add_argument("--postgres", default="corridor-router-postgres-1")
    parser.add_argument("--payout-api", default="corridor-router-payout-api-1")
    parser.add_argument("--only", choices=list(SCENARIOS), nargs="*")
    args = parser.parse_args()
    platform = Platform(args)
    for name in args.only or SCENARIOS:
        # An alert that is still open from before would not be mailed again.
        wait_for(platform.recovered, "breakers closed again", 180)
        wait_for(platform.quiet, "earlier alerts are over", 420)
        SCENARIOS[name](platform)
    print("\nAll failure tests passed.")


if __name__ == "__main__":
    main()
