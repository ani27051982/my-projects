# Author: Animesh Kumar Dubey
"""Live FX: the rate feed, partner quotes and the correction of the spread forecast."""

import json
import ssl
import threading
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
import redis

from app import fx_worker
from app.fx import FxSpreadForecaster, SpreadForecast
from app.fx_feed import DRIFT_KEY, LiveSpread, RateFeed, parse_rates
from app.fx_worker import SENDER_ZONE, FxWorker, PartnerQuotes, partner_client, partner_urls
from app.guardrails import choose_route
from app.health import HealthMonitor
from app.policy import NeuralLinearPolicy
from app.resilience import Unavailable
from tests.fakes import FakeProducer

# The shape of https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml
ECB = b"""<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><gesmes:subject>Reference rates
</gesmes:subject><Cube><Cube time='2026-12-22'><Cube currency='USD' rate='1.2000'/>
<Cube currency='GBP' rate='0.8600'/><Cube currency='SGD' rate='1.5300'/>
<Cube currency='INR' rate='104.00'/></Cube></Cube></gesmes:Envelope>"""


def _http(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_rates_are_read_in_the_ecb_format():
    rates = parse_rates(ECB)
    assert rates.day == date(2026, 12, 22)
    assert rates.mid("INR-EUR") == pytest.approx(1 / 104)
    assert rates.mid("INR-USD") == pytest.approx(1.2 / 104)
    assert rates.mid("INR-AED") == pytest.approx(1.2 * 3.6725 / 104), "pegged to the dollar"
    without_usd = parse_rates(ECB.replace(b"'USD'", b"'JPY'"))
    assert "AED" not in without_usd.per_euro


@pytest.mark.parametrize(
    "broken",
    [
        ECB.replace(b"104.00", b"-1"),
        ECB.replace(b"'INR'", b"'SEK'"),
        ECB.replace(b"time=", b"when="),
        b"<html>Sorry</html>",
        b"Service down",
    ],
)
def test_a_bad_feed_answer_is_never_used(broken, store):
    feed = RateFeed("http://feed", store, _http(lambda r: httpx.Response(200, content=broken)))
    with pytest.raises(Unavailable):
        feed.rates()


def test_feed_outage_uses_the_stored_rates_until_they_are_too_old(store):
    answers = {"up": True}
    today = [date(2026, 12, 23)]
    feed = RateFeed(
        "http://feed",
        store,
        _http(lambda r: httpx.Response(200 if answers["up"] else 503, content=ECB)),
        today=lambda: today[0],
    )
    fresh = feed.rates()
    answers["up"] = False
    assert feed.rates() == fresh
    today[0] = date(2026, 12, 30)
    with pytest.raises(Unavailable, match="2026-12-22"):
        feed.rates()


def test_the_correction_moves_the_forecast_and_expires(store):
    now = [1000.0]
    live = LiveSpread(store, read_every=5, max_age=60, clock=lambda: now[0])
    plain = {"atlas-swift": SpreadForecast(28, 35), "summit-sepa": SpreadForecast(38, 40)}
    assert live.adjust("INR-EUR", plain)["atlas-swift"].p50 == 28
    store.hset(DRIFT_KEY, "INR-EUR|atlas-swift", json.dumps([12.5, 1000.0]))
    store.hset(DRIFT_KEY, "INR-EUR|summit-sepa", json.dumps([-90, 1000.0]))
    assert live.adjust("INR-EUR", plain)["atlas-swift"].p50 == 28, "read every five seconds"
    now[0] = 1006
    moved = live.adjust("INR-EUR", plain)
    assert (moved["atlas-swift"].p50, moved["atlas-swift"].p90) == (40.5, 47.5)
    assert moved["summit-sepa"].p50 == 0, "a spread is never negative"
    assert live.adjust("INR-USD", plain)["atlas-swift"].p50 == 28, "per corridor"
    now[0] = 1061
    assert live.adjust("INR-EUR", plain)["atlas-swift"].p50 == 28, "too old to use"

    class Down:
        def hgetall(self, key):
            raise redis.ConnectionError("down")

    live.client = Down()
    now[0] = 1070
    assert live.adjust("INR-EUR", plain)["atlas-swift"].p50 == 28


def test_a_partner_that_widens_its_spread_loses_the_route(eur_context, eur_routes, store):
    shipped = Path(__file__).parents[1] / "models"
    policy = NeuralLinearPolicy.load(shipped / "policy.npz")
    forecaster = FxSpreadForecaster.load(shipped / "fx_forecaster.joblib")

    def decide():
        return choose_route(
            eur_context,
            eur_routes,
            "p-1",
            policy,
            HealthMonitor(),
            forecaster=forecaster,
            live_spread=LiveSpread(store),
        )

    before = decide()
    at = datetime.now(SENDER_ZONE).timestamp()
    store.hset(DRIFT_KEY, f"INR-EUR|{before.route_id}", json.dumps([200, at]))
    after = decide()
    assert after.inputs["spread_bps"][before.route_id] > 200
    assert before.propensities[before.route_id] > 0.5 > after.propensities[before.route_id]
    assert after.route_id != before.route_id


def _worker(store, quotes_handler, feed_ok=True, producer=None):
    feed = RateFeed(
        "http://feed",
        store,
        _http(lambda r: httpx.Response(200 if feed_ok else 500, content=ECB)),
        today=lambda: date(2026, 12, 23),
    )
    quotes = PartnerQuotes(
        partner_urls({"PARTNER_BASE_URL": "http://partners/"}), _http(quotes_handler)
    )
    return FxWorker(
        feed,
        quotes,
        FxSpreadForecaster(),
        store,
        producer or FakeProducer(),
        now=lambda: datetime(2026, 12, 23, 10, 30, tzinfo=SENDER_ZONE),
    )


def test_every_partner_is_observed_and_shared(store):
    mid = parse_rates(ECB)

    def quote(request):
        partner = request.url.path.split("/")[1]
        corridor = request.url.params["corridor"]
        if partner == "harbor-fx":
            return httpx.Response(200, json={"rate": 0 if corridor == "INR-EUR" else "x"})
        if partner == "meridian-pay":
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={"rate": mid.mid(corridor) * (1 - 50 / 1e4)})

    producer = FakeProducer()
    worker = _worker(store, quote, producer=producer)
    assert worker.round() == 9, "five corridors, without the two partners that gave no quote"
    drift, at = json.loads(store.hget(DRIFT_KEY, "INR-EUR|atlas-swift"))
    assert drift == pytest.approx(50 - 28) and at > 0
    worker.round()
    assert json.loads(store.hget(DRIFT_KEY, "INR-EUR|atlas-swift"))[0] == pytest.approx(22)
    topic, value, key, _ = producer.sent[0]
    event = json.loads(value)
    assert topic == "corridor.fx-observations" and key == b"atlas-swift"
    assert event["spreadBps"] == pytest.approx(50) and event["hour"] == 10 and event["weekday"]
    assert worker.quotes.guards["meridian-pay"].open
    assert _worker(store, quote, feed_ok=False).round() == 9, "the stored rates are recent"
    store.flushall()
    assert _worker(store, quote, feed_ok=False).round() == 0


def test_rounds_go_on_when_redis_fails(store, monkeypatch):
    worker = _worker(store, lambda r: httpx.Response(500))
    rounds = []

    def failing_round():
        rounds.append(1)
        if len(rounds) == 1:
            raise redis.ConnectionError("down")
        worker.stop()
        return 0

    monkeypatch.setattr(worker, "round", failing_round)
    worker.run(every=0.01)
    assert len(rounds) == 2


def test_mutual_tls_is_used_when_a_certificate_is_set(monkeypatch):
    loaded = []

    class Context(ssl.SSLContext):
        def load_cert_chain(self, cert, key):
            loaded.append((cert, key))

    monkeypatch.setattr(
        fx_worker.ssl, "create_default_context", lambda cafile: Context(ssl.PROTOCOL_TLS_CLIENT)
    )
    partner_client(
        {"PARTNER_CLIENT_CERT": "c.pem", "PARTNER_CLIENT_KEY": "k.pem", "PARTNER_CA_CERT": "ca"}
    )
    assert loaded == [("c.pem", "k.pem")]


def test_main_wires_everything(redis_url, store, monkeypatch):
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setenv("PARTNER_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("FX_FEED_URL", "http://127.0.0.1:9/feed.xml")
    monkeypatch.setenv("FX_INTERVAL_SECONDS", "0.05")
    monkeypatch.setattr(fx_worker.kafka, "producer", FakeProducer)
    closed = []

    class Logs:
        def shutdown(self):
            closed.append(True)

    monkeypatch.setattr(fx_worker, "setup_logging", lambda name: Logs())
    stop = fx_worker.signal.raise_signal
    threading.Timer(0.3, lambda: stop(fx_worker.signal.SIGTERM)).start()
    fx_worker.main()
    monkeypatch.setattr(fx_worker, "setup_logging", lambda name: None)
    threading.Timer(0.3, lambda: stop(fx_worker.signal.SIGTERM)).start()
    fx_worker.main()
    assert closed == [True]
