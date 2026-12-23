"""Column layout shared by every flight and weather source, real or simulated."""

# Author: Animesh Kumar Dubey
LEG_COLUMNS = [
    "leg_id",
    "tail_no",
    "flight_no",
    "carrier",
    "origin",
    "dest",
    "sched_dep",
    "sched_arr",
    "act_dep",
    "act_arr",
    "dep_delay",
    "arr_delay",
    "service_date",
]
WEATHER_COLUMNS = ["station", "observed_at", "temp_c", "wind_kt", "gust_kt", "visibility_mi", "precip_in"]
