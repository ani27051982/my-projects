"""Airport facts from the airportsdata package (MIT licence)."""

# Author: Animesh Kumar Dubey
from functools import cache
from zoneinfo import ZoneInfo

import airportsdata


@cache
def _iata() -> dict[str, dict]:
    return airportsdata.load("IATA")


def info(iata: str) -> dict:
    return _iata()[iata]


def tz(iata: str) -> ZoneInfo:
    return ZoneInfo(info(iata)["tz"])


def known(iata: str) -> bool:
    return iata in _iata()
