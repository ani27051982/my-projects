# Author: Animesh Kumar Dubey
"""Each guarded outgoing call falls back the way the design says: LLM down -> NOTAM review queue and template
briefing; Redis down -> cache miss; METAR or NOTAM feed down -> cycle skipped, replay unaffected."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS / "notam"))
sys.path.insert(0, str(TESTS / "briefing"))
from briefing_samples import NOTAMS, NOW, OPTIONS, RISK, WEATHER  # noqa: E402
from notam_fakes import RWY, FakeDatabase, FakeRedis  # noqa: E402

from crewops.briefing.app import create_app as briefing_app  # noqa: E402
from crewops.briefing.facts import FactSheet  # noqa: E402
from crewops.briefing.service import BriefingService  # noqa: E402
from crewops.briefing.store import BriefingStore  # noqa: E402
from crewops.briefing.writer import BriefingWriter  # noqa: E402
from crewops.common.bus import MemoryBus  # noqa: E402
from crewops.common.config import Settings  # noqa: E402
from crewops.common.resilience import BreakerState, CircuitBreaker  # noqa: E402
from crewops.common.telemetry import Metrics  # noqa: E402
from crewops.ingest import sources  # noqa: E402
from crewops.ingest.service import build_default as ingest_default  # noqa: E402
from crewops.ingest.service import build_poller  # noqa: E402
from crewops.ingest.service import create_app as ingest_app  # noqa: E402
from crewops.notam.app import create_app as notam_app  # noqa: E402
from crewops.notam.cache import NotamCache  # noqa: E402
from crewops.notam.llm import LlmClient, LlmUnavailable, TransientLlmError, make_backend  # noqa: E402
from crewops.notam.service import NotamService  # noqa: E402
from crewops.notam.store import NotamRepository, ReviewQueue  # noqa: E402


class Counter:
    """An httpx handler that always answers with one status and counts the calls."""

    def __init__(self, status=503):
        self.status = status
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        return httpx.Response(self.status)


def down_llm(handler, threshold=2, metrics=None):
    breaker = CircuitBreaker(
        "llm", failure_threshold=threshold, reset_timeout=60, failure_on=(TransientLlmError,), metrics=metrics
    )
    return LlmClient(
        "http://llm/v1",
        "qwen",
        retries=0,
        transport=httpx.MockTransport(handler),
        sleep=lambda s: None,
        breaker=breaker,
        metrics=metrics,
    )


# LLM down -> NOTAM review queue ------------------------------------------------------------------------------
def test_llm_down_sends_notams_to_review_and_stops_calling_once_open():
    handler, metrics, db = Counter(), Metrics("notam-service"), FakeDatabase()
    backend = down_llm(handler, threshold=2, metrics=metrics)
    service = NotamService(
        backend,
        NotamRepository(db),
        ReviewQueue(db),
        bus=MemoryBus(),
        cache=NotamCache(FakeRedis(), "notam-v1", backend.model_id, metrics=metrics),
        settings=Settings(prompt_version="notam-v1"),
        metrics=metrics,
    )
    outcomes = [service.parse(f"A123{k}/26", "KJFK", RWY.replace("A1234", f"A123{k}")) for k in range(4)]
    assert [o.status for o in outcomes] == ["REVIEW"] * 4
    assert handler.calls == 2  # complete_json asks twice per NOTAM; the breaker opened after the 2nd failure
    assert "HTTP 503" in outcomes[0].issues[0]
    assert all("circuit llm is open" in o.issues[0] for o in outcomes[1:])
    assert len(service.review.list()) == 4  # nothing dropped
    client = TestClient(notam_app(service))
    body = client.get("/health/breakers").json()
    names = {b["name"]: b["state"] for b in body["breakers"]}
    assert body["status"] == "DEGRADED" and names == {"llm": "OPEN", "redis-notam-cache": "CLOSED"}
    assert (
        metrics.registry.get_sample_value(
            "crewops_events_total",
            {"service": "notam-service", "topic": "notam.parsed.v1", "outcome": "llm_unavailable"},
        )
        == 3
    )


def test_llm_client_maps_open_circuit_and_full_bulkhead_to_unavailable():
    handler = Counter()
    client = down_llm(handler, threshold=1)
    with pytest.raises(Exception, match="no answer after 1 attempts"):
        client.complete([])
    with pytest.raises(LlmUnavailable, match="open"):
        client.complete([])
    client.bulkhead.max_wait = 0
    client.breaker.reset()
    for _ in range(client.bulkhead.max_concurrent):
        client.bulkhead.acquire()
    with pytest.raises(LlmUnavailable, match="bulkhead"):
        client.complete([])
    assert client.breakers == [client.breaker]


def test_make_backend_builds_a_guarded_client_from_settings():
    settings = Settings(
        llm_model="qwen",
        llm_base_url="http://vllm:8000/v1",
        breaker_failures=7,
        breaker_reset_s=12,
        llm_max_concurrency=3,
        llm_retries=1,
        llm_timeout_s=5,
    )
    client = make_backend(settings, Metrics("t"))
    assert client.breaker.failure_threshold == 7 and client.breaker.reset_timeout == 12
    assert client.bulkhead.max_concurrent == 3 and client.retry.max_attempts == 2


def test_notam_cache_short_circuits_while_redis_is_down():
    redis = FakeRedis(broken=True)
    cache = NotamCache(redis, "notam-v1", "m", metrics=Metrics("t"))
    for _ in range(5):
        assert cache.get(RWY) is None
    assert cache.errors == 5 and cache.redis.breaker.state is BreakerState.OPEN
    redis.broken = False  # while open, Redis is not even asked
    assert cache.get(RWY) is None and cache.redis.breaker.rejected >= 2


# LLM down -> template briefing -------------------------------------------------------------------------------
def test_llm_down_gives_template_briefing_and_no_second_call_while_open():
    handler, db = Counter(), FakeDatabase()
    facts = FactSheet.build("S-20261223-AM", RISK, [OPTIONS], NOTAMS, WEATHER, now=NOW)
    service = BriefingService(BriefingWriter(down_llm(handler, threshold=1)), BriefingStore(db), bus=MemoryBus())
    first = service.create(facts, "dispatcher")
    assert first["template_fallback"] and first["grounded"] and handler.calls == 1
    second = service.create(facts, "crew")
    assert second["template_fallback"] and handler.calls == 1  # the open breaker answered, not the server
    body = TestClient(briefing_app(service)).get("/health/breakers").json()
    assert body["status"] == "DEGRADED" and body["breakers"][0]["name"] == "llm"


# METAR and NOTAM feeds ---------------------------------------------------------------------------------------
NOW_UTC = datetime(2026, 12, 23, 14, 30, tzinfo=UTC)
METARS = "KJFK 231351Z 27022G35KT 2 1/2SM BR 05/01 A2992 RMK P0012\nKATL 231352Z 18008KT 10SM 12/08 A3001\n\ngarbage\n"


class FakeWeather:
    name = "fake-weather"

    def __init__(self):
        self.breaker = CircuitBreaker("fake-weather", failure_threshold=1)
        self.down = False

    @property
    def breakers(self):
        return [self.breaker]

    def fetch(self, stations):
        def get():
            if self.down:
                raise sources.TransientSourceError("feed down")
            return [sources.observation(line, NOW_UTC) for line in METARS.splitlines()[:2]]

        return self.breaker.call(get)


class FakeNotams:
    name = "fake-notams"

    def fetch(self, stations):
        return [{"notam_id": "A1234/26", "station": "KJFK", "text": RWY}]


def test_metar_time_rolls_back_a_month_and_decodes_lines():
    assert sources.metar_time(23, 13, 51, NOW_UTC) == datetime(2026, 12, 23, 13, 51, tzinfo=UTC)
    assert sources.metar_time(31, 23, 0, datetime(2027, 1, 1, 1, tzinfo=UTC)) == datetime(2026, 12, 31, 23, tzinfo=UTC)
    obs = sources.observation(METARS.splitlines()[0], NOW_UTC)
    assert obs["station"] == "KJFK" and obs["gust_kt"] == 35 and obs["precip_in"] == 0.12
    assert sources.observation("", NOW_UTC) is None and sources.observation("KJFK AUTO", NOW_UTC) is None


def test_poller_publishes_new_items_and_skips_a_source_whose_circuit_is_open():
    bus, weather = MemoryBus(), FakeWeather()
    poller = sources.SourcePoller(bus, ["kjfk", " katl", ""], weather=weather, notams=FakeNotams(), remember=10)
    first = poller.poll_once()
    assert first["weather"] == {"status": "ok", "published": 2, "fetched": 2}
    assert first["notams"]["published"] == 1 and poller.stations == ["KJFK", "KATL"]
    assert len(bus.messages["wx.observation.v1"]) == 2 and len(bus.messages["notam.raw.v1"]) == 1
    again = poller.poll_once()  # nothing new: already published items are remembered
    assert again["notams"]["published"] == 0 and again["weather"]["published"] == 0
    tiny = sources.SourcePoller(MemoryBus(), ["KJFK"], notams=FakeNotams(), remember=1)
    tiny._remember("old")
    assert tiny.poll_once()["notams"]["published"] == 1 and tiny._seen_set == {"notam:A1234/26"}
    weather.down = True
    failed = poller.poll_once()
    assert failed["weather"]["status"] == "unavailable" and failed["notams"]["status"] == "ok"
    skipped = poller.poll_once()
    assert "circuit fake-weather is open" in skipped["weather"]["error"]
    assert sources.SourcePoller(bus, ["KJFK"]).poll_once()["weather"] == {"status": "off", "published": 0}

    client = TestClient(ingest_app(bus, poller=poller))
    assert client.post("/sources/poll").json()["weather"]["status"] == "unavailable"
    status = client.get("/sources/status").json()
    assert status["configured"] and status["stations"] == ["KJFK", "KATL"]
    assert client.get("/health/breakers").json()["status"] == "DEGRADED"
    assert client.get("/replay/status").json()["state"] == "IDLE"  # the replay side is untouched
    plain = TestClient(ingest_app(MemoryBus()))
    assert plain.post("/sources/poll").status_code == 404
    assert plain.get("/sources/status").json() == {"configured": False}
    assert plain.get("/health/breakers").json() == {"status": "UP", "breakers": []}


def test_poller_run_loop_stops_and_survives_a_bad_cycle():
    import threading

    class Exploding:
        name = "x"

        def fetch(self, stations):
            raise RuntimeError("bug")

    stop = threading.Event()
    poller = sources.SourcePoller(MemoryBus(), ["KJFK"], weather=Exploding())
    stop.set()
    poller.run(stop, 0.01)  # one cycle, the error is logged, then it stops


def test_awc_fetcher_reads_metars_retries_and_opens_its_circuit():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text=METARS)

    fetcher = sources.AwcMetarFetcher(
        "https://awc.test/api/data", clock=lambda: NOW_UTC, transport=httpx.MockTransport(handler)
    )
    obs = fetcher.fetch(["KJFK", "KATL"])
    assert [o["station"] for o in obs] == ["KJFK", "KATL"] and "ids=KJFK%2CKATL" in seen[0]
    assert fetcher.fetch([]) == [] and fetcher.breakers == [fetcher.breaker]
    fetcher.close()

    replies = iter([httpx.ReadTimeout("slow"), httpx.ConnectError("refused"), 503, 429, 503, 503])

    def flaky(request):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(reply)

    sleeps = []
    down = sources.AwcMetarFetcher(
        "https://awc.test/api/data", transport=httpx.MockTransport(flaky), retries=2, sleep=sleeps.append
    )
    with pytest.raises(sources.TransientSourceError, match="HTTP 503"):
        down.fetch(["KJFK"])  # timeout, refused, 503: three attempts, breaker opens at the third
    assert down.breaker.state is BreakerState.OPEN and len(sleeps) == 2
    with pytest.raises(sources.ResilienceError):
        down.fetch(["KJFK"])
    bad = sources.AwcMetarFetcher("https://awc.test", transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(sources.SourceError, match="404"):
        bad.fetch(["KJFK"])
    assert bad.breaker.state is BreakerState.CLOSED  # a 404 is our mistake, not an outage


def test_notam_fetcher_reads_json_and_rejects_bad_answers():
    items = [
        {"notam_id": "A1/26", "station": "KJFK", "text": "RWY CLSD"},
        {"id": "A2/26", "icao": "KLGA", "text": "TWY CLSD"},
        {"text": "no id"},
    ]
    good = sources.HttpNotamFetcher(
        "https://notams.test", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=items))
    )
    assert [n["notam_id"] for n in good.fetch(["KJFK"])] == ["A1/26", "A2/26"]
    for reply in (httpx.Response(200, text="<html>"), httpx.Response(200, json={"items": []})):
        fetcher = sources.HttpNotamFetcher(
            "https://notams.test", transport=httpx.MockTransport(lambda r, reply=reply: reply)
        )
        with pytest.raises(sources.SourceError):
            fetcher.fetch(["KJFK"])


def test_ingest_factories_read_the_environment(monkeypatch):
    poller = build_poller(MemoryBus(), {"METAR_URL": "", "NOTAM_URL": "https://notams.test", "AIRPORTS": "KBOS"})
    assert poller.weather is None and isinstance(poller.notams, sources.HttpNotamFetcher)
    assert poller.stations == ["KBOS"]
    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    monkeypatch.delenv("POLL_EVERY_S", raising=False)
    app = ingest_default()
    client = TestClient(app)
    names = [b["name"] for b in client.get("/health/breakers").json()["breakers"]]
    assert names == ["metar-source"] and app.state.poller.stations[0] == "KATL"


def test_poller_run_loop_polls_again_until_stopped():
    class Counting:
        name = "counting"

        def __init__(self):
            self.calls = 0

        def fetch(self, stations):
            self.calls += 1
            return []

    class TwoWaits:
        """A stop event that lets the loop wait once and is set at the second wait."""

        def __init__(self):
            self.waits = []

        def wait(self, seconds):
            self.waits.append(seconds)
            return len(self.waits) >= 2

    weather, stop = Counting(), TwoWaits()
    poller = sources.SourcePoller(MemoryBus(), ["KJFK"], weather=weather)
    poller.run(stop, 30.0)
    assert weather.calls == 2 and stop.waits == [30.0, 30.0]
    assert poller.last["weather"] == {"status": "ok", "published": 0, "fetched": 0}
