"""Numbers a decoder may not pass on. Pure."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone


_LAST_TIME = 253370764800                            # the year 9999: datetime ends a year later, and a stale time is added to this


def number(value) -> float | None:
    """`value` as a finite float (a number, or a string holding one), else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def moment(value) -> float | None:
    """`value` as a time in seconds since 1970 that can be written down, else None."""
    seconds = number(value)
    return seconds if seconds is not None and 0 < seconds < _LAST_TIME else None


def utc(epoch) -> datetime:
    """Seconds since 1970 as a time in UTC. datetime.fromtimestamp asks the operating system, and Windows refuses a time before 1970."""
    try:
        return datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=float(epoch))
    except OverflowError as exc:
        raise ValueError("not a time: {!r}".format(epoch)) from exc


def usable(record: dict) -> bool:
    """Drop every top-level NaN or infinity from the record. False when it states a position that is none: such a record is not published.

    A NaN compares as false with everything, so it slips through limits and merge rules, and PostgreSQL refuses the JSON it is written in."""
    if "_ts" in record and moment(record["_ts"]) is None:
        del record["_ts"]                            # a reader takes "now" for a missing time; an impossible one stops the drawing
    for key in [k for k, v in record.items() if isinstance(v, float) and not math.isfinite(v)]:
        if key in ("lat_deg", "lon_deg"):
            return False
        del record[key]
    lat, lon = record.get("lat_deg"), record.get("lon_deg")
    if lat == 0 and lon == 0:
        return False                                 # what a device without a fix sends; nobody tracks anything at that point in the Atlantic
    return not (isinstance(lat, (int, float)) and abs(lat) > 90 or isinstance(lon, (int, float)) and abs(lon) > 180)
