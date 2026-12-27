# Author: Animesh Kumar Dubey
"""Training data from the payout database and ClickHouse, and the weekly report."""

import json
import smtplib
import uuid
from datetime import UTC, date, datetime, timedelta

import httpx
import numpy as np
import psycopg
import pytest

from app import dataset, train, weekly_report
from app.dataset import export_decisions, export_spreads, load_decisions, load_spreads
from app.features import Context
from app.fx import FxSpreadForecaster
from app.guardrails import choose_route
from app.health import HealthMonitor
from app.model import TrainConfig
from app.simulator import CORRIDOR_ROUTES, ROUTES, CorridorSimulator
from app.weekly_report import Summariser, build, last_monday, template_summary
from tests.test_workers import event, payout_event

DAY = date(2026, 12, 16)


def _store_payouts(conn, policy, forecaster, count, seed=5):
    """Fill the payout database the way the Java service does, from the policy's own answers."""
    sim = CorridorSimulator(seed=seed)
    start = datetime(2026, 12, 16, 1, tzinfo=UTC)
    with conn.cursor() as cur:
        for i in range(count):
            ctx = sim.sample_context()
            routes = [ROUTES[r] for r in CORRIDOR_ROUTES[ctx.corridor]]
            choice = choose_route(
                ctx, routes, f"p-{i}", policy, HealthMonitor(), forecaster=forecaster
            )
            outcome = sim.outcome(ctx, ROUTES[choice.route_id])
            payout, decision, at = uuid.uuid4(), uuid.uuid4(), start + timedelta(seconds=10 * i)
            route = ROUTES[choice.route_id]
            fee = ctx.amount * route.fee_bps / 1e4 + route.fixed_fee if outcome.success else 0
            cur.execute(
                "INSERT INTO payouts.payout (id, merchant_id, idempotency_key, request_hash, "
                "amount, source_currency, target_currency, corridor, purpose, merchant_tier, "
                "beneficiary_name, beneficiary_account, status, created_at, updated_at) VALUES "
                "(%s, 'm', %s, 'h', %s, 'INR', %s, %s, %s, %s, 'Asha Rao', 'DE89', %s, %s, %s)",
                (
                    payout,
                    f"k-{payout}"[:64],
                    ctx.amount,
                    ctx.corridor[4:],
                    ctx.corridor,
                    ctx.purpose,
                    ctx.merchant_tier,
                    "COMPLETED" if outcome.success else "FAILED",
                    at,
                    at,
                ),
            )
            cur.execute(
                "INSERT INTO payouts.route_decision (id, payout_id, attempt_no, policy_version, "
                "mode, chosen_route, propensities, inputs, explored, created_at) "
                "VALUES (%s, %s, 1, %s, %s, %s, %s, %s, %s, %s)",
                (
                    decision,
                    payout,
                    choice.policy_version,
                    choice.mode,
                    choice.route_id,
                    json.dumps(choice.propensities),
                    json.dumps(choice.inputs),
                    choice.explored,
                    at,
                ),
            )
            cur.execute(
                "INSERT INTO payouts.attempt (id, payout_id, decision_id, attempt_no, route_id, "
                "status, latency_ms, fee_amount, created_at, updated_at, message_id) "
                "VALUES (%s, %s, %s, 1, %s, %s, 300, %s, %s, %s, %s)",
                (
                    uuid.uuid4(),
                    payout,
                    decision,
                    choice.route_id,
                    "SETTLED" if outcome.success else "SOFT_FAILED",
                    fee,
                    at,
                    at + timedelta(seconds=2),
                    f"{payout.hex}-1",
                ),
            )
    conn.commit()


@pytest.fixture
def payouts(database_url, trained):
    policy, _, out = trained
    forecaster = FxSpreadForecaster.load(out / "fx_forecaster.joblib")
    with psycopg.connect(database_url) as conn:
        conn.execute("TRUNCATE payouts.attempt, payouts.route_decision, payouts.payout CASCADE")
        _store_payouts(conn, policy, forecaster, 400)
        yield conn


def _spreads(clickhouse, count=600):
    sim = CorridorSimulator(seed=9)
    rows = []
    for i in range(count):
        ctx = sim.sample_context()
        route = sim.candidates(ctx)[i % 3]
        rows.append(
            json.dumps(
                {
                    "eventId": str(uuid.uuid4()),
                    "corridor": ctx.corridor,
                    "routeId": route.route_id,
                    "partner": route.partner,
                    "rail": route.rail,
                    "amount": ctx.amount,
                    "hour": ctx.hour,
                    "weekday": ctx.weekday,
                    "midRate": 0.01,
                    "quotedRate": 0.0099,
                    "spreadBps": sim.sample_spread(ctx, route),
                    "occurredAt": f"2026-12-16T{i % 24:02d}:00:00Z",
                }
            ).encode()
        )
    clickhouse.insert("fx_observations", rows)


def test_real_traffic_is_exported_and_trains_a_model(payouts, clickhouse, tmp_path, monkeypatch):
    _spreads(clickhouse)
    assert export_decisions(payouts, DAY, tmp_path) == 400
    assert export_decisions(payouts, DAY, tmp_path) == 400, "a second run replaces the day"
    assert export_decisions(payouts, DAY + timedelta(days=1), tmp_path) == 0
    assert export_spreads(clickhouse, DAY, tmp_path) == 600
    assert export_spreads(clickhouse, DAY + timedelta(days=1), tmp_path) == 0
    files = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*.*"))
    assert files == [
        "decisions/date=2026-12-16/part.parquet",
        "spreads/date=2026-12-16/part.parquet",
    ]
    raw = (tmp_path / files[0]).read_bytes()
    assert b"Asha" not in raw and b"DE89" not in raw, "no personal data leaves the database"

    log = load_decisions(tmp_path)
    assert len(log["actions"]) == 400 and set(np.unique(log["success"])) == {0.0, 1.0}
    paid = log["success"] == 1
    assert (log["cost"][paid] > 0).all() and (log["cost"][~paid] == 0).all()
    assert all(abs(p.sum() - 1) < 1e-4 for p in log["probs"])
    pairs, spreads = load_spreads(tmp_path)
    assert len(pairs) == 600 and isinstance(pairs[0][0], Context) and spreads.min() >= 0

    with pytest.raises(ValueError, match="400 decisions .* at least 2000"):
        train.run(data=tmp_path)
    monkeypatch.setattr(train, "MIN_REAL_DECISIONS", 100)
    report = train.run(data=tmp_path, out_dir=tmp_path / "m", config=TrainConfig(epochs=2, seed=1))
    assert report["data"] == "real traffic" and report["simulator_truth"] == {}
    assert report["rows"] == 400 and (tmp_path / "m" / "policy.onnx").exists()
    assert load_decisions(tmp_path / "nothing")["feats"] == []


def test_export_command(
    payouts, clickhouse, clickhouse_url, database_url, tmp_path, monkeypatch, capsys
):
    today = datetime.now(UTC).date()
    payouts.execute("UPDATE payouts.route_decision SET created_at = now()")
    payouts.commit()
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("CLICKHOUSE_URL", clickhouse_url)
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-only")
    monkeypatch.setenv("CLICKHOUSE_DATABASE", "corridor_test")
    assert dataset.main(["--out", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"decisions": 400, "spreads": 0}
    assert (tmp_path / "decisions" / f"date={today}" / "part.parquet").exists()


@pytest.fixture
def week(clickhouse):
    """One good week and a worse one after it."""
    rows = [payout_event(occurredAt="2026-12-08T10:00:00Z") for _ in range(10)]
    rows += [payout_event() for _ in range(6)]
    rows += [payout_event("FAILED"), payout_event("FAILED"), payout_event("REJECTED")]
    clickhouse.insert("payouts", [json.dumps(r).encode() for r in rows])
    tries = [event("summit-sepa", True) for _ in range(6)]
    tries += [event("harbor-swift", False) for _ in range(2)]
    clickhouse.insert("attempts", [json.dumps(r).encode() for r in tries])
    _spreads(clickhouse, 30)
    return clickhouse


def _llm(text, status=200):
    def handler(request):
        body = json.loads(request.content)
        assert "calculate nothing" in body["messages"][0]["content"]
        return httpx.Response(status, json={"choices": [{"message": {"content": text}}]})

    return Summariser("http://vllm/", "m", httpx.Client(transport=httpx.MockTransport(handler)))


MONDAY = date(2026, 12, 14)


def test_the_report_has_the_right_figures(week):
    text = build(week, MONDAY, None)
    assert "6 of 9 payouts were completed (2 failed, 1 rejected by compliance)." in text
    assert "The success rate was 75.0%, against 100.0% the week before." in text
    assert "The weakest route was harbor-swift at 0%." in text
    assert "The most common failure was TM01, 2 times." in text
    assert "| harbor-swift | 2 |" in text and "Summary written by a template" in text


def test_amounts_in_different_currencies_are_not_added(clickhouse):
    paid = [payout_event(corridor="INR-EUR"), payout_event(corridor="INR-EUR")]
    paid += [payout_event(corridor="INR-AED", amount=700), payout_event("FAILED")]
    paid += [payout_event(corridor="INR-AED", amount=50, occurredAt="2026-12-08T10:00:00Z")]
    clickhouse.insert("payouts", [json.dumps(r).encode() for r in paid])
    tries = [event(success=True, corridor=c) for c in ("INR-EUR", "INR-EUR", "INR-AED")]
    clickhouse.insert("attempts", [json.dumps(r).encode() for r in tries])
    text = build(clickhouse, MONDAY, None)
    assert "| currency | paid this week | paid last week |" in text
    assert "| AED | 700 | 50 |" in text and "| EUR | 200.5 | 0 |" in text
    assert "| harbor-swift | AED | 10.5 |" in text and "| harbor-swift | EUR | 21 |" in text
    assert "900.5" not in text and "31.5" not in text


def test_the_llm_may_write_but_not_invent(week):
    good = build(
        week, MONDAY, _llm("Completed payouts fell to 6 of 9; harbor-swift failed 2 times.")
    )
    assert "fell to 6 of 9" in good and "by the language model" in good
    for summariser in (_llm("Volume rose 137.9% this week."), _llm("  "), _llm("6", status=500)):
        text = build(week, MONDAY, summariser)
        assert "by a template" in text and "137.9%" not in text


def test_an_empty_week_and_weeks_without_data(clickhouse):
    text = build(clickhouse, MONDAY, None)
    assert "There were no payouts this week." in text and "No data." in text
    counts = {"payouts": 2, "completed": 2, "failed": 0, "rejected": 0}
    only_payouts = {
        "this_week": {**counts, "success_percent": 100.0},
        "last_week": {"success_percent": None},
        "routes": [],
        "failure_reasons": [],
    }
    summary = template_summary(only_payouts)
    assert summary.startswith("2 of 2") and "weakest" not in summary
    assert last_monday(date(2026, 12, 23)) == MONDAY


class _Smtp:
    sent: list = []

    def __init__(self, host, port, timeout):
        self.log = [host, port]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        _Smtp.sent.append(self.log)

    def starttls(self):
        self.log.append("tls")

    def login(self, user, password):
        self.log.append(user)

    def send_message(self, message):
        self.log.append(message["Subject"])


def test_report_command_writes_and_mails(week, clickhouse_url, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLICKHOUSE_URL", clickhouse_url)
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "test-only")
    monkeypatch.setenv("CLICKHOUSE_DATABASE", "corridor_test")
    monkeypatch.setenv("SMTP_HOST", "mail")
    monkeypatch.setenv("REPORT_TO", "ops@example.invalid")
    monkeypatch.setattr(smtplib, "SMTP", _Smtp)
    assert weekly_report.main(["--out", str(tmp_path), "--week", "2026-12-16"]) == 0
    assert (tmp_path / "week-2026-12-14.md").read_text().startswith("# Payout operations")
    assert _Smtp.sent[-1] == ["mail", 587, "Payout operations, week of 2026-12-14"]
    monkeypatch.setenv("SMTP_USER", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    monkeypatch.setenv("VLLM_URL", "http://127.0.0.1:9")
    weekly_report.main(["--out", str(tmp_path), "--week", "2026-12-16"])
    assert _Smtp.sent[-1][2:4] == ["tls", "u"], "a password is only sent over TLS"
    monkeypatch.delenv("SMTP_HOST")
    weekly_report.main(["--out", str(tmp_path)])
    assert len(list(tmp_path.glob("week-*.md"))) == 2 or "2026-12-14" in capsys.readouterr().out
