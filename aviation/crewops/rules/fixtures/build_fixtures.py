"""Writes the shared duty-rule fixtures that both the Java legality guard and the Python rule
checker must agree on. Expected verdicts are worked out by hand from rules/part117.json.

Run: python rules/fixtures/build_fixtures.py
"""
# Author: Animesh Kumar Dubey
import json
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).parent
TZ = "-05:00"


def leg(day: date, dep: str, arr: str, arr_day: date | None = None) -> dict:
    return {"dep": f"{day.isoformat()}T{dep}:00{TZ}", "arr": f"{(arr_day or day).isoformat()}T{arr}:00{TZ}"}


def duty(day: date, *pairs: tuple[str, str]) -> list[dict]:
    return [leg(day, d, a) for d, a in pairs]


D = date(2026, 3, 2)
CASES = []


def case(name, history, proposed, legal, violations, why):
    CASES.append({"name": name, "rule_set": "part117.json", "history": history, "proposed": proposed,
                  "expect": {"legal": legal, "violations": sorted(violations)}, "why": why})


case("legal_two_legs", [], duty(D, ("08:00", "10:00"), ("11:00", "13:00")), True, [],
     "Report 07:00, 2 segments: limit 14 h, FDP 6 h, flight time 4 h.")
case("fdp_exceeded_four_legs", [], duty(D, ("08:00", "10:00"), ("11:00", "13:00"), ("14:00", "16:00"), ("18:30", "20:30")),
     False, ["FDP_MAX"], "Report 07:00, 4 segments: limit 13 h, FDP 13.5 h.")
case("flight_time_exceeded", [], duty(D, ("08:00", "12:00"), ("12:45", "16:00"), ("16:45", "19:00")),
     False, ["FLIGHT_TIME_MAX"], "Flight time 9.5 h over the 9 h limit for a 07:00 report; FDP 12 h is legal.")
case("early_report_band", [], duty(D, ("04:30", "06:30"), ("07:30", "09:30"), ("10:30", "12:45")),
     False, ["FDP_MAX"], "Report 03:30 falls in the 9 h band; FDP 9.25 h.")
case("min_rest_violation", [duty(D, ("14:00", "20:00"))], duty(D + timedelta(days=1), ("06:00", "08:00")),
     False, ["MIN_REST"], "Released 20:30, next report 05:00: 8.5 h of rest.")
case("min_rest_exactly_ten", [duty(D, ("14:00", "20:00"))], duty(D + timedelta(days=1), ("07:30", "09:30")),
     True, [], "Released 20:30, next report 06:30: exactly 10 h of rest is enough.")
six = [duty(D + timedelta(days=i), ("08:00", "12:00"), ("13:00", "17:30")) for i in range(5)]
case("fdp_168h_exceeded", six, duty(D + timedelta(days=5), ("08:00", "12:00"), ("13:00", "17:30")),
     False, ["FDP_168H"], "Six days of 10.5 h FDP is 63 h in 168 h, over 60.")
case("fdp_168h_within", six, duty(D + timedelta(days=5), ("08:00", "14:00")),
     True, [], "Five days of 10.5 h plus one of 7 h is 59.5 h.")
every_other = [duty(D + timedelta(days=2 * i), ("08:00", "12:00"), ("13:00", "17:30")) for i in range(11)]
case("flight_time_672h_exceeded", every_other, duty(D + timedelta(days=22), ("08:00", "12:00"), ("13:00", "17:30")),
     False, ["FLIGHT_TIME_672H"], "Twelve duties of 8.5 h flight time in 23 days is 102 h, over 100.")
case("flight_time_672h_within", every_other[:10], duty(D + timedelta(days=20), ("08:00", "12:00"), ("13:00", "17:30")),
     True, [], "Eleven duties of 8.5 h is 93.5 h.")
case("seven_segments_legal", [], duty(D, ("07:00", "07:45"), ("08:15", "09:00"), ("09:30", "10:15"), ("10:45", "11:30"),
                                       ("12:00", "12:45"), ("13:15", "14:00"), ("14:30", "15:15")),
     True, [], "Report 06:00 with 7 segments: limit 10.5 h, FDP 9.25 h.")
case("rest_and_fdp_both", [duty(D, ("15:00", "21:00"))],
     duty(D + timedelta(days=1), ("08:00", "10:00"), ("11:00", "13:00"), ("14:00", "16:00"), ("18:30", "20:30")),
     False, ["FDP_MAX", "MIN_REST"], "Rest 9.5 h and FDP 13.5 h over the 13 h limit.")
case("late_report_flight_time", [], [leg(D, "00:00", "09:00")],
     False, ["FLIGHT_TIME_MAX"], "Report 23:00 the evening before: 8 h flight-time limit, 9 h flown; FDP 10 h equals its limit.")
case("fdp_exactly_at_limit", [], duty(D, ("08:00", "10:00"), ("13:00", "15:00"), ("18:00", "20:00")),
     True, [], "Report 07:00, 3 segments: FDP 13 h equals the 13 h limit.")
E = D + timedelta(days=7)
case("partly_inside_168h",
     [duty(D, ("16:30", "20:30")) + [leg(D, "21:30", "02:00", D + timedelta(days=1))]]
     + [duty(D + timedelta(days=i), ("08:00", "12:00"), ("13:00", "17:30")) for i in range(2, 6)],
     duty(E, ("08:00", "12:00"), ("13:00", "17:30")),
     False, ["FDP_168H"], "The window starts at 17:30 on day one, 2 h after the first duty began: 8.5 h of its 10.5 h lie "
     "inside, and with four duties and the proposed one of 10.5 h that is 61 h, over 60.")

# Case 13 reports at 23:00 on the previous day.
CASES[12]["proposed"] = [{"dep": f"{(D + timedelta(days=1)).isoformat()}T00:00:00{TZ}",
                          "arr": f"{(D + timedelta(days=1)).isoformat()}T09:00:00{TZ}"}]

for c in CASES:
    (OUT / f"{c['name']}.json").write_text(json.dumps(c, indent=2) + "\n")
print(f"wrote {len(CASES)} fixtures")
