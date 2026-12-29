"""The exact bytes of the force-track messages of direct mode and of the NVG items, as hashes, under a frozen clock. A change that
is meant to change nothing must leave every one as it is. The hashes were taken from the code of v0.5.0; to print the present
ones, from the repository root: PYTHONPATH=.:control:generated .venv/bin/python -m tests.test_golden_bytes"""

from __future__ import annotations

import hashlib

import pytest

from layers.vendors.sitaware import force_tracks as force
from layers.vendors.sitaware import sitaware_layer

NOW = 1791885330.25
USER = {"uid": "ANDROID-7e82", "callsign": "Alpha (1)", "lat_deg": 54.76, "lon_deg": 25.26, "alt_m": 120.0, "heading_deg": 370, "speed_ms": 10,
        "cot_type": "a-f-G-U-C", "tak_role": "Medic", "tak_team": "Cyan", "tak_platform": "ATAK-CIV", "cot_time_epoch_s": 1791885326.0}
LONG = "x" * 45                                              # "EMERGENCY " + 45 + " Red " is 60 characters: the cut falls on a space
CHANGES = {
    "moving": {}, "standing": {"speed_ms": 0.0}, "bare": {"speed_ms": None, "heading_deg": None, "alt_m": None},
    "air": {"cot_type": "a-f-A-C-F"}, "sea": {"cot_type": "a-f-S-X"}, "infantry": {"cot_type": "a-f-G-U-C-I", "tak_role": None},
    "hq": {"tak_role": "HQ"}, "no-callsign": {"callsign": None}, "no-role": {"tak_role": None}, "no-team": {"tak_team": None},
    "device-only": {"tak_role": None, "tak_team": None}, "emergency": {"emergency_str": "911 Alert"},
    "emergency-no-team": {"emergency_str": "911 Alert", "tak_team": None}, "emergency-no-role": {"emergency_str": "911 Alert", "tak_role": None},
    "emergency-alone": {"emergency_str": "911 Alert", "tak_role": None, "tak_team": None},
    "emergency-cut": {"emergency_str": LONG, "tak_team": "Red"}, "long-team": {"tak_team": " " + "Very Long Team " * 5},
    "odd": {"callsign": "<x>&'\"\u0105\u010d\x00" * 4, "uid": "A'B<>&\u0119", "tak_team": "<&>"},
    "south-west": {"lat_deg": -54.9999999, "lon_deg": -25.9999999}, "text-numbers": {"lat_deg": "54.5", "lon_deg": "25.5"},
    "record-time": {"cot_time_epoch_s": None, "_ts": 1791885000.0}, "no-time": {"cot_time_epoch_s": 1e300},
    "wrap": {"heading_deg": -10, "speed_ms": -3}, "no-position": {"lat_deg": None}, "zero": {"lat_deg": 0.0, "lon_deg": 0.0},
    "marker": {"tak_platform": None, "tak_role": None, "tak_team": None}, "nan": {"lat_deg": float("nan")},
}
RECORDS = {name: dict(USER, **change) for name, change in CHANGES.items()}
SENDERS = {
    "default": force.Sender(system="TAK-1"), "country": force.Sender(system="TAK-1", country="LTU"),
    "long-country": force.Sender(system="TAK-1", country="LITHUANIA"), "empty-country": force.Sender(system="TAK-1", country=""),
    "1.4": force.Sender(system="TAK-1", version="1.4"), "app6d": force.Sender(system="TAK-1", symbols="APP-6(D)"),
    "odd-system": force.Sender(system="T<&>"),
}

TRACK = {"uid": "T-1", "callsign": "OBJ 1", "lat_deg": 54.7, "lon_deg": 25.3, "_ts": 1791885300.0, "_src": "asterix"}
ITEMS = {
    "air": ({"squawk": "7700", "aircraft_type": "B738", "alt_baro_ft": 35000, "speed_ms": 200.0, "heading_deg": 90,
             "exercise": True, "also_reported_by": ["mqtt"]}, "SFAPMF---------"),
    "sea": ({"_src": "ais", "mmsi": "277000000", "sog_ms": 5.0, "cog_deg": 180, "destination": "LT KLJ", "draught_m": 4.2}, "SNSPX----------"),
    "land": ({"_src": "tak", "tak_team": "Cyan", "tak_role": "Medic", "tak_platform": "ATAK-CIV", "alt_m": 100.0,
              "remarks": "first line\nsecond: line"}, "SFGPUSM----A---"),
    "drone": ({"_src": "sapient", "uas_manufacturer": "Maker", "uas_model": "M1", "uas_serial": "S-1", "alt_m": 80.0,
               "classification": "unclassified", "derived": "sapient"}, "SHAPMFQ--------"),
    "radar": ({"_src": "asterix", "msg_type": "north_marker", "sac": 1, "sic": 2, "radar_range_m": 100000, "rotation_s": 4.0}, "SNGPESR--------"),
    "alarm": ({"_src": "tak", "emergency_str": "911 Alert", "remarks": "[!!! EMERGENCY: 911 ALERT !!!]\ntwo", "tak_team": "Red"}, "SFGPUCI----A---"),
}


def digest(data: bytes | None) -> str:
    return "none" if data is None else hashlib.sha256(data).hexdigest()[:20]


def messages() -> dict:
    found = {}
    for kind, build in (("nffi", force.nffi), ("ffi", force.ffi)):
        for name, record in RECORDS.items():
            found["{} {}".format(kind, name)] = digest(build(record, SENDERS["default"], NOW))
        for setting, sender in SENDERS.items():
            found["{} with {}".format(kind, setting)] = digest(b"".join(build(r, sender, NOW) or b"-" for r in RECORDS.values()))
    return found


def pin_libraries(monkeypatch) -> None:
    """The clock and the two remark lines that depend on which optional libraries are installed (MGRS grid, local time zone)."""
    monkeypatch.setattr("time.time", lambda: NOW)
    monkeypatch.setitem(sitaware_layer._build_remarks.__globals__, "_mgrs_lines", lambda lat, lon: ["MGRS: pinned"])
    monkeypatch.setitem(sitaware_layer._build_remarks.__globals__, "_local_clock_suffix", lambda *args: "")


def items() -> dict:
    found = {}
    for name, (record, sidc) in ITEMS.items():
        item = sitaware_layer.track_to_nvg_item(dict(TRACK, **record), sidc, valid_until=NOW + 60)
        found["nvg {}".format(name)] = digest(None if item is None else "\n".join(item).encode("utf-8"))
    return found


EXPECTED_MESSAGES = {
    "nffi moving": "6d596cdf4973f52e22d6",
    "nffi standing": "1c8ad1f347a477fbfeb1",
    "nffi bare": "91501cea9b478373fcf3",
    "nffi air": "b7dc6faa80872ebd486d",
    "nffi sea": "d0b9587d2ff231201a92",
    "nffi infantry": "7a8507a6faba3f0c4b1f",
    "nffi hq": "765144af31d79abe7dbc",
    "nffi no-callsign": "a1f1df87cbd2b9bdabe7",
    "nffi no-role": "7a8507a6faba3f0c4b1f",
    "nffi no-team": "d5f498755388dc106eec",
    "nffi device-only": "ea4f32ebdceb74afe264",
    "nffi emergency": "ebf591b12dc3d4a97ff1",
    "nffi emergency-no-team": "b197d4b7044c94f4e381",
    "nffi emergency-no-role": "d593994f3f63a79193e6",
    "nffi emergency-alone": "834d5b8ecee261e9c534",
    "nffi emergency-cut": "4d3118baa64be721ae07",
    "nffi long-team": "af967d478d86c2429392",
    "nffi odd": "d878515569eaa121c466",
    "nffi south-west": "74b863828fef21153949",
    "nffi text-numbers": "bf423a8750ff98096884",
    "nffi record-time": "cbeb64b8024f762581fd",
    "nffi no-time": "bf9c1a949ead51b66ddd",
    "nffi wrap": "54eb407f91d8ff21af73",
    "nffi no-position": "none",
    "nffi zero": "none",
    "nffi marker": "none",
    "nffi nan": "none",
    "nffi with default": "8523bec7cdeb07b150d5",
    "nffi with country": "26e3cae7424f45b84697",
    "nffi with long-country": "3893411d49fad70e2352",
    "nffi with empty-country": "4684de021612b5fe273f",
    "nffi with 1.4": "34765c63b4cce41b54bf",
    "nffi with app6d": "8523bec7cdeb07b150d5",
    "nffi with odd-system": "088a060fb8c17bdb858b",
    "ffi moving": "5542926e8b742ad70534",
    "ffi standing": "5542926e8b742ad70534",
    "ffi bare": "5542926e8b742ad70534",
    "ffi air": "f034bdd9d3a1f030c410",
    "ffi sea": "f0436c43bfdcf174499a",
    "ffi infantry": "6f43d97c9ce5b2bf9207",
    "ffi hq": "02a11dc1ce08b59280ca",
    "ffi no-callsign": "1b4d5ed9745cc9ab9a84",
    "ffi no-role": "6f43d97c9ce5b2bf9207",
    "ffi no-team": "5542926e8b742ad70534",
    "ffi device-only": "6f43d97c9ce5b2bf9207",
    "ffi emergency": "5542926e8b742ad70534",
    "ffi emergency-no-team": "5542926e8b742ad70534",
    "ffi emergency-no-role": "6f43d97c9ce5b2bf9207",
    "ffi emergency-alone": "6f43d97c9ce5b2bf9207",
    "ffi emergency-cut": "5542926e8b742ad70534",
    "ffi long-team": "5542926e8b742ad70534",
    "ffi odd": "33c0add622fc1f357b31",
    "ffi south-west": "8c5f735d928f64dd44bb",
    "ffi text-numbers": "1a3b5edb6d1aaf1bc743",
    "ffi record-time": "e43a881882d4fd4e727f",
    "ffi no-time": "f4125332f6e3b9e9097e",
    "ffi wrap": "5542926e8b742ad70534",
    "ffi no-position": "none",
    "ffi zero": "none",
    "ffi marker": "none",
    "ffi nan": "none",
    "ffi with default": "8ebcdab1320f4a5d6681",
    "ffi with country": "7abf31c8217f432487a4",
    "ffi with long-country": "16f320e709dd9c0ddd2e",
    "ffi with empty-country": "5cde4dd06344b310f7d7",
    "ffi with 1.4": "8ebcdab1320f4a5d6681",
    "ffi with app6d": "254e911338c5254749fc",
    "ffi with odd-system": "4b39ca62a1746e40f34e",
}
EXPECTED_ITEMS: dict = {
    "nvg air": "3ce75a28398618b66376",
    "nvg sea": "b96ce57f22a613c0ce5d",
    "nvg land": "c5ac5f1114489b52ee78",
    "nvg drone": "e0511445dcac894912f6",
    "nvg radar": "bb353edcd32488a67b5a",
    "nvg alarm": "3fe057497446674db312",
}


def test_every_force_track_message_of_direct_mode_is_byte_for_byte_as_before(monkeypatch):
    monkeypatch.setattr("time.time", lambda: NOW)
    assert messages() == EXPECTED_MESSAGES


def test_every_nvg_item_is_byte_for_byte_as_before(monkeypatch):
    pin_libraries(monkeypatch)
    assert items() == EXPECTED_ITEMS


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        pin_libraries(patch)
        for table, found in (("EXPECTED_MESSAGES", messages()), ("EXPECTED_ITEMS", items())):
            print(table, "= {\n" + "".join('    "{}": "{}",\n'.format(*row) for row in found.items()) + "}")
