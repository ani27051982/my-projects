"""Loader for the BTS Reporting Carrier On-Time Performance monthly CSV (PREZIP downloads).

Local times are converted to UTC with each airport's time zone. Cancelled and diverted flights,
and rows without a tail number, are dropped.
"""

# Author: Animesh Kumar Dubey
from pathlib import Path

import pandas as pd
import polars as pl

from crewops.data import nyc
from crewops.data.schema import LEG_COLUMNS

BTS_COLUMNS = [
    "FlightDate",
    "Reporting_Airline",
    "Tail_Number",
    "Flight_Number_Reporting_Airline",
    "Origin",
    "Dest",
    "CRSDepTime",
    "DepDelay",
    "CRSArrTime",
    "ArrDelay",
    "Cancelled",
    "Diverted",
]
URL = "https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{year}_{month}.zip"


def load_csv(path: Path) -> pd.DataFrame:
    raw = (
        pl.read_csv(path, columns=BTS_COLUMNS, infer_schema_length=0)
        .filter((pl.col("Cancelled").cast(pl.Float64) == 0) & (pl.col("Diverted").cast(pl.Float64) == 0))
        .filter(pl.col("Tail_Number").is_not_null() & (pl.col("Tail_Number") != ""))
        .filter(pl.col("DepDelay").is_not_null() & pl.col("ArrDelay").is_not_null())
    )
    df = raw.to_pandas()
    date = pd.to_datetime(df["FlightDate"])
    frame = pd.DataFrame(
        {
            "year": date.dt.year,
            "month": date.dt.month,
            "day": date.dt.day,
            "sched_dep_time": df["CRSDepTime"].astype(int),
            "sched_arr_time": df["CRSArrTime"].astype(int),
            "dep_delay": df["DepDelay"].astype(float),
            "arr_delay": df["ArrDelay"].astype(float),
            "carrier": df["Reporting_Airline"],
            "flight": df["Flight_Number_Reporting_Airline"].astype(int),
            "tailnum": df["Tail_Number"],
            "origin": df["Origin"],
            "dest": df["Dest"],
        }
    )
    return nyc.frame_to_legs(frame)[LEG_COLUMNS]
