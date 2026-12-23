# Author: Animesh Kumar Dubey
"""The BTS on-time CSV loader and the nycflights13 month filter."""

from datetime import UTC, date, datetime

import pandas as pd

from crewops.data import bts, nyc
from crewops.data.schema import LEG_COLUMNS

HEADER = [*bts.BTS_COLUMNS, "Year", "DivAirportLandings"]  # extra BTS columns are ignored


def _row(**kw):
    base = {
        "FlightDate": "2024-07-01",
        "Reporting_Airline": "DL",
        "Tail_Number": "N301DL",
        "Flight_Number_Reporting_Airline": "1201",
        "Origin": "ATL",
        "Dest": "ORD",
        "CRSDepTime": "0830",
        "DepDelay": "12.00",
        "CRSArrTime": "0945",
        "ArrDelay": "5.00",
        "Cancelled": "0.00",
        "Diverted": "0.00",
        "Year": "2024",
        "DivAirportLandings": "0",
    }
    base.update(kw)
    return base


def _write(path, rows):
    pd.DataFrame(rows, columns=HEADER).to_csv(path, index=False)
    return path


def test_load_csv_keeps_flown_legs_and_converts_local_times_to_utc(tmp_path):
    rows = [
        _row(),
        _row(Flight_Number_Reporting_Airline="1202", Cancelled="1.00"),  # cancelled
        _row(Flight_Number_Reporting_Airline="1203", Diverted="1.00"),  # diverted
        _row(Flight_Number_Reporting_Airline="1204", Tail_Number=""),  # no tail
        _row(Flight_Number_Reporting_Airline="1205", DepDelay=""),  # no delay
        _row(
            Flight_Number_Reporting_Airline="2210",
            Origin="LAX",
            Dest="SEA",
            Tail_Number="N7WN",
            Reporting_Airline="WN",
            CRSDepTime="2350",
            CRSArrTime="0215",
            DepDelay="-3.00",
            ArrDelay="-10.00",
        ),
    ]
    legs = bts.load_csv(_write(tmp_path / "ontime.csv", rows))
    assert list(legs.columns) == LEG_COLUMNS
    assert sorted(legs["flight_no"]) == ["DL1201", "WN2210"]
    atl = legs.set_index("flight_no").loc["DL1201"]
    # 08:30 in Atlanta in July is UTC-4.
    assert atl["sched_dep"] == pd.Timestamp(datetime(2024, 7, 1, 12, 30, tzinfo=UTC))
    assert atl["act_dep"] - atl["sched_dep"] == pd.Timedelta(minutes=12)
    assert atl["act_arr"] - atl["sched_arr"] == pd.Timedelta(minutes=5)
    assert atl["tail_no"] == "N301DL" and atl["carrier"] == "DL" and atl["service_date"] == date(2024, 7, 1)
    assert atl["leg_id"] == "DL1201-ATL-20240701T1230"
    red_eye = legs.set_index("flight_no").loc["WN2210"]
    # Arrives after midnight: the arrival moves to the next day, so it is after the departure.
    assert red_eye["sched_arr"] > red_eye["sched_dep"]
    assert red_eye["sched_arr"] - red_eye["sched_dep"] == pd.Timedelta(hours=2, minutes=25)
    assert red_eye["dep_delay"] == -3.0


def test_load_csv_with_only_dropped_rows_gives_no_legs(tmp_path):
    rows = [_row(Cancelled="1.00"), _row(Flight_Number_Reporting_Airline="9", Tail_Number="")]
    legs = bts.load_csv(_write(tmp_path / "empty.csv", rows))
    assert legs.empty and list(legs.columns) == LEG_COLUMNS


def test_bts_download_url_names_the_month():
    assert bts.URL.format(year=2024, month=7).endswith("_2024_7.zip")


def test_nyc_month_filter_keeps_only_the_months_asked_for():
    legs = nyc.load_legs([2])
    assert not legs.empty
    months = set(pd.to_datetime(legs["service_date"]).dt.month)
    assert months == {2}
