"""Tests for the METAR codec, the replay feed and the ingest app."""

# Author: Animesh Kumar Dubey
import time
from datetime import UTC, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from crewops.common.bus import DeliveryError, MemoryBus
from crewops.data import network_sim as ns
from crewops.ingest import metar
from crewops.ingest.replay import FLIGHT_TOPIC, STATUSES, WX_TOPIC, Replayer, flight_events, timeline, weather_events
from crewops.ingest.service import ReplayRequest, create_app, simulated_source
from crewops.ingest.sources import SourcePoller


@pytest.fixture(scope="module")
def day():
    net = ns.build_network(ns.NetworkConfig(seed=9, days=1, n_tails=12))
    sim = ns.simulate_day(net, 0, [ns.Storm("ATL", 15, 2, 90.0)])
    return sim.actual, ns.observations(sim.weather, seed=1)


@given(
    temp=st.floats(-30, 45),
    wind=st.floats(0, 60),
    gust=st.one_of(st.none(), st.floats(10, 80)),
    vis=st.floats(0.25, 10),
    precip=st.floats(0, 2),
)
@settings(max_examples=100, deadline=None)
def test_metar_round_trip(temp, wind, gust, vis, precip):
    at = datetime(2026, 6, 2, 15, 51, tzinfo=UTC)
    raw = metar.encode("KATL", at, temp, wind, gust, vis, precip)
    got = metar.decode(raw)
    assert got["station"] == "KATL" and (got["day"], got["hour"], got["minute"]) == (2, 15, 51)
    assert got["wind_kt"] == round(wind)
    assert got["gust_kt"] == (round(gust) if gust else None)
    assert got["visibility_mi"] == pytest.approx(10.0 if vis >= 10 else round(vis * 4) / 4)
    assert got["temp_c"] == round(temp)
    assert got["precip_in"] == pytest.approx(precip, abs=0.0051)  # hundredths of an inch
    assert got["thunderstorm"] == (round(round(precip, 2) * 100) > 0)  # encode rounds to hundredths first


def test_metar_decodes_a_real_style_line_and_handles_missing_fields():
    got = metar.decode("KORD 021551Z 27015G28KT 1 1/2SM +TSRA M02/M05 A2992 RMK P0045")
    assert got["gust_kt"] == 28 and got["visibility_mi"] == 1.5 and got["temp_c"] == -2 and got["precip_in"] == 0.45
    assert metar.decode("KDFW 021551Z VRB03KT 10SM 25/20 A2992")["wind_kt"] == 3
    assert metar.decode("")["station"] is None
    sparse = metar.encode("KDFW", datetime(2026, 6, 2, tzinfo=UTC), None, float("nan"), None, 2.0, None)
    assert "BR" in sparse and "RMK" not in sparse and "KT" not in sparse
    assert metar._num("x") is None and metar._vis(0.5) == "1/2SM" and metar._vis(3.0) == "3SM"


def test_flight_events_follow_the_contract_and_order(day):
    legs, obs = day
    events = timeline(legs, obs)
    assert [e.at for e in events] == sorted(e.at for e in events)
    bus = MemoryBus()
    assert Replayer(bus, events, speed=0).run() == len(events)
    flights = bus.messages[FLIGHT_TOPIC]
    assert len(flights) == 3 * len(legs) and len(bus.messages[WX_TOPIC]) == len(obs)
    assert {f["status"] for f in flights} <= set(STATUSES)
    by_leg: dict[str, list[str]] = {}
    for f in flights:
        by_leg.setdefault(f["leg_id"], []).append(f["status"])
    assert all(v == ["SCHEDULED", "DEPARTED", "ARRIVED"] for v in by_leg.values())
    raw = bus.messages[WX_TOPIC][0]["raw"]
    assert raw.startswith(bus.messages[WX_TOPIC][0]["station"])


def test_cancelled_legs(day):
    legs = day[0].head(3).copy()
    legs.loc[legs.index[0], ["act_dep", "act_arr"]] = pd.NaT
    legs.loc[legs.index[0], ["dep_delay", "arr_delay"]] = float("nan")
    legs.loc[legs.index[1], "dep_delay"] = float("nan")
    events = flight_events(legs)
    first = [e.payload["status"] for e in events if e.key == legs.iloc[0]["leg_id"]]
    assert first == ["SCHEDULED", "CANCELLED"]
    bus = MemoryBus()
    Replayer(bus, sorted(events), speed=0).run()
    assert len(bus.messages[FLIGHT_TOPIC]) == len(events)
    assert weather_events(day[1].head(0)) == []


def test_speed_factor_stop_and_resume(day):
    legs, _ = day
    events = timeline(legs.head(5))
    waits: list[float] = []
    bus = MemoryBus()
    r = Replayer(bus, events, speed=60.0, sleep=waits.append)
    assert r.status()["state"] == "IDLE" and r.status()["sim_time"] is None
    r.run()
    span = (events[-1].at - events[0].at).total_seconds()
    assert sum(waits) == pytest.approx(span / 60.0)
    assert r.status()["state"] == "DONE"

    stopper = Replayer(MemoryBus(), events, speed=60.0, sleep=lambda s: stopper.stop())
    assert stopper.run() == 1 and stopper.status()["state"] == "STOPPED"
    stopper._sleep = None
    stopper.speed = 0
    assert stopper.run() == len(events) - 1 and stopper.offset == len(events)
    early = Replayer(MemoryBus(), events, speed=0)
    early.stop()
    assert early.run(start=2) == len(events) - 2


def test_wait_uses_the_stop_event_without_a_sleep_function():
    r = Replayer(MemoryBus(), [], speed=1.0)
    t0 = time.perf_counter()
    r.stop()
    r.wait(5.0)
    r.wait(0.0)
    assert time.perf_counter() - t0 < 1.0
    assert r.run() == 0 and r.status()["state"] == "DONE"


def test_stop_between_wait_and_publish(day):
    events = timeline(day[0].head(2))
    bus = MemoryBus()
    r = Replayer(bus, events, speed=1.0)
    r.wait = lambda s: r.stop() if s > 0 else None
    assert r.run() == 1 and r.status()["state"] == "STOPPED"


def test_app_replays_a_simulated_day():
    bus = MemoryBus()
    client = TestClient(create_app(bus))
    assert client.get("/replay/status").json()["state"] == "IDLE"
    resp = client.post("/replay", json={"seed": 2, "day": 0, "speed": 0})
    assert resp.status_code == 200
    for _ in range(200):
        if client.get("/replay/status").json()["state"] == "DONE":
            break
        time.sleep(0.05)
    status = client.get("/replay/status").json()
    assert status["state"] == "DONE" and status["offset"] == status["total"] > 0
    assert bus.messages[FLIGHT_TOPIC] and bus.messages[WX_TOPIC]
    assert client.post("/replay/stop").json()["state"] == "DONE"


def test_app_refuses_a_second_replay_and_stops(day):
    legs, obs = day
    client = TestClient(create_app(MemoryBus(), source=lambda req: (legs, obs)))
    assert client.post("/replay", json={"speed": 0.001}).status_code == 200
    assert client.post("/replay", json={"speed": 0.001}).status_code == 409
    stopped = client.post("/replay/stop").json()
    assert stopped["state"] == "STOPPED"
    assert client.post("/replay", json={"speed": 0, "day": 40}).status_code == 422


def test_simulated_source_with_storm():
    legs, obs = simulated_source(ReplayRequest(seed=3, day=0, storm_hub="ORD"))
    assert len(legs) > 200 and len(obs) > 0


def test_replayed_legs_are_the_ones_the_crews_fly():
    from crewops.data.crews import build_world

    legs, _ = simulated_source(ReplayRequest(seed=7, day=0))
    world = build_world(ns.build_network(ns.NetworkConfig(seed=7, days=3)))
    flown = {leg for p in world.pairings.values() for leg in p.leg_ids}
    replayed = set(legs["leg_id"])
    assert replayed <= set(world.legs["leg_id"]) and len(replayed & flown) > 0.9 * len(replayed)


def test_stop_from_a_subscriber_ends_the_run_before_the_next_event(day):
    events = timeline(day[0].head(3))
    bus = MemoryBus()
    r = Replayer(bus, events, speed=0)
    bus.subscribe(events[0].topic, lambda event: r.stop())
    assert r.run() == 1
    assert r.status()["state"] == "STOPPED" and r.status()["offset"] == 1
    assert r.run() == 1 and r.offset == 2  # a new run resumes from where it stopped


def test_service_stop_without_a_replay_or_a_thread():
    from crewops.ingest.service import ReplayService

    svc = ReplayService(MemoryBus(), source=lambda req: (pd.DataFrame(), None))
    assert svc.stop() == {"state": "IDLE", "offset": 0, "total": 0}
    svc.replayer = Replayer(MemoryBus(), [], speed=0)  # a replayer that was never started on a thread
    assert svc.stop()["state"] == "IDLE" and svc.replayer._stop.is_set()


def test_metar_without_visibility_or_weather_has_neither_group():
    at = datetime(2026, 6, 2, 15, 51, tzinfo=UTC)
    raw = metar.encode("KDEN", at, temp_c=20.0, wind_kt=12.0)
    assert raw == "KDEN 021551Z AUTO 27012KT 20/16 A2992"
    assert metar.decode(raw)["visibility_mi"] is None and not metar.decode(raw)["thunderstorm"]


@pytest.mark.parametrize(
    ("group", "miles"),
    [("M1/4SM", 0.25), ("1/2SM", 0.5), ("P6SM", 6.0), ("M1/8SM", 0.125), ("2 1/4SM", 2.25), ("10SM", 10.0)],
)
def test_visibility_below_and_above_the_scale_is_read(group, miles):
    got = metar.decode(f"KATL 021552Z 00000KT {group} FG VV002 18/18 A2992")
    assert got["visibility_mi"] == miles and got["station"] == "KATL"


@pytest.mark.parametrize("prefix", ["METAR ", "SPECI ", ""])
def test_the_report_type_in_front_is_not_the_station(prefix):
    from crewops.ingest.sources import observation

    raw = f"{prefix}KATL 021552Z 00000KT M1/4SM FG VV002 18/18 A2992"
    got = observation(raw, datetime(2026, 6, 2, 16, 0, tzinfo=UTC))
    assert (got["station"], got["visibility_mi"], got["raw"]) == ("KATL", 0.25, raw)


class FlakyBus(MemoryBus):
    """The broker does not confirm the first `fail` messages."""

    def __init__(self, fail: int) -> None:
        super().__init__()
        self.fail = fail

    def publish(self, topic, key, payload):
        if self.fail > 0:
            self.fail -= 1
            raise DeliveryError("broker away")
        return super().publish(topic, key, payload)


def test_the_replay_waits_for_the_broker_and_skips_no_event(day):
    legs, _ = day
    events = timeline(legs.head(3))
    bus, pauses = FlakyBus(fail=2), []
    rep = Replayer(bus, events, speed=0, sleep=pauses.append)
    assert rep.run() == len(events) and rep.state == "DONE" and len(pauses) == 2
    assert [m["event_id"] for m in bus.messages["flight.status.v1"]] == [e.payload["event_id"] for e in events]


def test_an_observation_the_broker_did_not_take_is_published_in_the_next_cycle():
    class Weather:
        name = "w"

        def fetch(self, stations):
            obs = {"station": "KJFK", "observed_at": "2026-06-01T12:51:00+00:00", "raw": "KJFK 011251Z"}
            return [obs | dict.fromkeys(("temp_c", "wind_kt", "gust_kt", "visibility_mi", "precip_in"))]

    bus = FlakyBus(fail=1)
    poller = SourcePoller(bus, ["KJFK"], weather=Weather())
    assert poller.poll_once()["weather"]["status"] == "undelivered"
    assert poller.poll_once()["weather"]["published"] == 1 and poller.poll_once()["weather"]["published"] == 0
