"""TAK output: what does not move and does not change is sent once, then as a slow keep-alive (layers/vendors/tak/on_change.py)."""

import re
from datetime import datetime

import pytest

from c2.tak import TakSink
from layers.vendors.tak import on_change
from layers.vendors.sitaware import sitaware_layer
from layers.vendors.tak import tak_layer as T
from protocols.vendors.random import tak_transport

SENSOR_KEY = "land/x/acoustic/neutral/sensor/json/status"
AIR_KEY = "air/x/adsb/civ/aircraft/json/abc"


class Sender:
    def __init__(self):
        self.sent, self.connects, self.gate = [], 1, None

    def send(self, xml):
        if self.gate is not None and not self.gate():
            return False
        self.sent.append(xml)
        return True

    def close(self):
        pass


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr("time.time", c)
    monkeypatch.setenv("TAK_KEEPALIVE_S", "300")           # the numbers below are for this period; the default has a test of its own
    monkeypatch.setattr("time.sleep", lambda s: __import__("threading").Event().wait())      # the sink's own threads stay parked
    return c


@pytest.fixture
def sink(clock):
    return TakSink([("192.0.2.1", 8089)], sender=Sender())


def sensor(clock, **more):
    return dict({"_src": "dronuradaras.lt", "_ts": clock.now, "sensor_type": "acoustic", "sensor_id": "S1", "sensor_name": "one",
                 "lat_deg": 54.7, "lon_deg": 25.3, "stale_s": 60}, **more)


def lifetime(xml):
    def at(name):
        return datetime.fromisoformat(re.search(name + r'="([^"]*)"', xml).group(1).replace("Z", "+00:00")).timestamp()
    return round(at("stale") - at("start"))


def run(sink, clock, seconds, step=15, key=SENSOR_KEY, make=None):
    """Report every `step` seconds, with the sink's tick in between."""
    for _ in range(int(seconds / step)):
        clock.now += step
        sink.offer(key, (make or (lambda: sensor(clock, last_seen=clock.now)))())
        sink._tick(clock.now)


def sent(sink):
    return sink.sender.sent


def test_an_unchanged_sensor_gets_a_long_lifetime_on_its_second_report_and_then_only_the_keepalive(sink, clock):
    run(sink, clock, 300)
    assert [lifetime(x) for x in sent(sink)] == [60, 900]      # the first as ever: the same lifetime as in SitaWare
    run(sink, clock, 30)
    assert len(sent(sink)) == 3


def test_detection_colour_and_its_fade_are_each_sent_once(sink, clock):
    run(sink, clock, 30)
    heard = clock.now + 15
    run(sink, clock, 345, make=lambda: sensor(clock, last_detection_ts=heard))
    types = [re.search(r'type="([^"]*)"', xml).group(1) for xml in sent(sink)]
    assert types == ["a-n-G-E-S", "a-n-G-E-S", "a-h-G-E-S", "a-u-G-E-S", "a-n-G-E-S"]


@pytest.mark.parametrize("change", [{"lat_deg": 54.8}, {"sensor_name": "two"}, {"last_detection_ts": 1_800_000_030.0},
                                    {"snapshot_url": "https://example.org/a.jpg"}, {"radius_km": 2}])
def test_what_a_user_sees_is_sent_at_once(sink, clock, change):
    run(sink, clock, 30)
    run(sink, clock, 15, make=lambda: sensor(clock, **change))
    assert len(sent(sink)) == 3 and lifetime(sent(sink)[-1]) == 900


def test_an_explicit_delete_goes_at_once_and_a_return_is_sent_again(sink, clock):
    run(sink, clock, 30)
    sink.offer(SENSOR_KEY, sensor(clock, _delete=True))
    assert 'type="t-x-d-d"' in sent(sink)[-1]
    run(sink, clock, 15)
    assert len(sent(sink)) == 4 and 'type="a-n-G-E-S"' in sent(sink)[-1]


def test_a_silent_source_has_its_object_deleted_when_its_own_stale_time_has_passed(sink, clock):
    run(sink, clock, 30)
    for _ in range(29):
        clock.now += 2
        sink._tick(clock.now)
    assert len(sent(sink)) == 2
    clock.now += 4
    sink._tick(clock.now)
    assert len(sent(sink)) == 3 and 'type="t-x-d-d"' in sent(sink)[-1]


def test_a_reconnect_sends_everything_again_without_a_new_report(sink, clock):
    run(sink, clock, 30)
    sink.sender.connects += 1
    clock.now += 2
    sink._tick(clock.now)
    assert len(sent(sink)) == 3 and lifetime(sent(sink)[-1]) == 900


def test_what_is_reported_once_keeps_its_own_lifetime_and_needs_no_delete(sink, clock):
    sink.offer(SENSOR_KEY, sensor(clock))
    clock.now += 100
    sink._tick(clock.now)
    assert [lifetime(x) for x in sent(sink)] == [60]


def test_what_a_closed_feed_gate_refused_is_not_counted_as_sent(sink, clock):
    sink.sender.gate = lambda: False
    run(sink, clock, 30)
    sink.sender.gate = lambda: True
    run(sink, clock, 15)
    assert len(sent(sink)) == 1


def test_a_moving_track_is_sent_exactly_as_today(sink, clock):
    make = lambda: {"icao24": "abc", "_ts": clock.now, "lat_deg": 54.7, "lon_deg": 25.3, "speed_ms": 80, "_src": "x"}
    run(sink, clock, 150, key=AIR_KEY, make=make)
    events = [x for x in sent(sink) if "t-x-d-d" not in x]
    assert len(events) >= 10 and {lifetime(x) for x in events} <= {120, 6}


def test_a_standing_track_is_quiet_after_three_reports_and_moves_without_delay(sink, clock):
    standing = {"icao24": "abc", "lat_deg": 54.7, "lon_deg": 25.3, "_src": "x"}
    run(sink, clock, 150, key=AIR_KEY, make=lambda: dict(standing, _ts=clock.now))
    assert [lifetime(x) for x in sent(sink)] == [120, 120, 900]
    run(sink, clock, 15, key=AIR_KEY, make=lambda: dict(standing, _ts=clock.now, lat_deg=54.701, speed_ms=8))
    assert len(sent(sink)) == 4 and lifetime(sent(sink)[-1]) == 120


def test_a_report_already_older_than_its_stale_time_is_not_given_a_long_life(sink, clock):
    sink.offer(SENSOR_KEY, sensor(clock, _ts=clock.now - 200))
    assert lifetime(sent(sink)[0]) == 60


def test_suppressed_marker_reports_keep_its_trail(sink, clock):
    standing = {"uid": "t1", "lat_deg": 54.7, "lon_deg": 25.3, "_src": "x", "stale_s": 60}
    trail = {"uid": "t1-TRAIL", "lat_deg": 54.7, "lon_deg": 25.3, "shape_style": "trail",
             "geometry": {"type": "LineString", "coordinates": [[25.3, 54.7], [25.4, 54.8]]}, "_src": "x"}
    sink.offer("air/x/y/hostile/uav/json/t1", dict(standing, _ts=clock.now))
    sink.offer("air/x/trail/line", dict(trail, _ts=clock.now))
    run(sink, clock, 290, step=10, key="air/x/y/hostile/uav/json/t1", make=lambda: dict(standing, _ts=clock.now))
    assert not [x for x in sent(sink) if "t-x-d-d" in x]


def test_two_server_connections_keep_their_own_state(clock):
    first, second = TakSink([("192.0.2.1", 1)], sender=Sender()), TakSink([("192.0.2.2", 1)], sender=Sender())
    run(first, clock, 45)
    run(second, clock, 15)
    assert len(sent(first)) == 2 and len(sent(second)) == 1


def test_keepalive_setting_refuses_nonsense_and_zero_turns_it_off(monkeypatch, clock):
    for text, wanted in (("", 60), ("nan", 60), ("inf", 60), ("-5", 60), ("x", 60), ("300", 300), ("999999", 3600), ("0", 0)):
        monkeypatch.setenv("TAK_KEEPALIVE_S", text)
        assert on_change.OnChange(Sender()).keepalive_s == wanted, text
    off = TakSink([("192.0.2.1", 1)], sender=Sender())
    run(off, clock, 60)
    assert len(sent(off)) == 4 and lifetime(sent(off)[0]) == 60


def test_by_default_a_late_client_waits_one_minute_at_most_and_the_lifetime_stays_longer(monkeypatch, clock):
    monkeypatch.delenv("TAK_KEEPALIVE_S")
    sink = TakSink([("192.0.2.1", 1)], sender=Sender())
    run(sink, clock, 195)
    assert [lifetime(x) for x in sent(sink)] == [60, 180, 180, 180]      # sent at 15, 30, 90 and 150 s


def test_the_tak_writer_says_whether_it_queued_and_counts_its_connections(monkeypatch):
    monkeypatch.setattr(tak_transport.TcpSender, "_run", lambda self: None)
    sender = tak_transport.TcpSender([("192.0.2.1", 1)])
    assert sender.connects == 0 and sender.send("<a/>") is True
    sender.gate = lambda: False
    assert sender.send("<a/>") is False


def zone(clock):
    return {"uid": "z1", "_ts": clock.now, "lat_deg": 54.7, "lon_deg": 25.3, "stale_s": 5400, "_src": "x",
            "geometry": {"type": "Polygon", "coordinates": [[[25.3, 54.7], [25.4, 54.7], [25.4, 54.8], [25.3, 54.7]]]}}


def test_a_silent_zone_is_deleted_because_clients_ignore_the_stale_time_of_shapes(sink, clock):
    run(sink, clock, 60, step=30, key="land/x/y/neutral/zone/json/z1", make=lambda: zone(clock))
    clock.now += 5401
    sink._tick(clock.now)
    assert 'type="t-x-d-d"' in sent(sink)[-1] and 'type="u-d-f"' in sent(sink)[-1]


def test_one_entry_that_fails_does_not_stop_the_sweep(clock):
    held = on_change.OnChange(Sender())
    event = '<event uid="u" type="a-n-G-E-S" start="2027-01-15T08:00:00.000Z" stale="2027-01-15T08:01:00.000Z"><point/></event>'
    render_bad = lambda: (_ for _ in ()).throw(RuntimeError("bad"))
    for _ in range(2):
        held.report("bad", {"_ts": clock.now}, [event], 60, render_bad)
        held.report("good", {"_ts": clock.now}, [event], 60, lambda: [event])
    held.sweep(lambda track: None)
    held.sender.connects += 1
    before = len(held.sender.sent)
    held.sweep(lambda track: None)
    assert len(held.sender.sent) == before + 1
    removed = []

    def remove(track):
        removed.append(track)
        raise RuntimeError("bad")

    clock.now += 61
    held.sweep(remove)
    assert len(removed) == 2 and not held.held


@pytest.mark.parametrize("bad", [{"_ts": 253402300000.0}, {"_ts": 1e300}, {"_ts": -1e300}, {"_ts": float("nan")}, {"_ts": "soon"},
                                 {"stale_s": float("inf")}, {"stale_s": "x"}, {"stale_s": 10800}, {"speed_ms": "fast"}, {"speed_ms": float("nan")},
                                 {"sensor_name": "</remarks>\nTIME: <event "}, {"shape_style": ["trail"]}])
def test_a_bad_record_offered_again_and_again_does_not_raise(sink, clock, bad):
    for _ in range(4):
        sink.offer(SENSOR_KEY, sensor(clock, **bad))
        clock.now += 15
        sink._tick(clock.now)
    sink.sender.connects += 1
    sink._tick(clock.now)


RADAR_KEY = "land/001-002/radar/friendly/radar/1-2/tracks/v1"


def radar(clock, **more):
    return dict({"_src": "ASTERIX CAT-34", "_ts": clock.now, "sensor_type": "radar", "sensor_id": "1-2", "sac": 1, "sic": 2,
                 "msg_type": "north_marker", "rotation_s": 4.0, "radar_clock_s": clock.now % 86400, "lat_deg": 54.7, "lon_deg": 25.3}, **more)


def test_a_standing_radar_site_is_sent_on_change_and_stays_while_silent_until_its_hold_ends(sink, clock):
    sink.radar._clock = clock

    def silent(seconds):
        for _ in range(int(seconds / 2)):
            clock.now += 2
            sink._radar_keepalive(set())
            sink._tick(clock.now)

    run(sink, clock, 240, step=4, key=RADAR_KEY, make=lambda: radar(clock))
    assert [lifetime(x) for x in sent(sink)] == [240, 900]
    run(sink, clock, 4, step=4, key=RADAR_KEY, make=lambda: radar(clock, sys_nogo=True))
    assert len(sent(sink)) == 3 and "SYSTEM DEGRADED" in sent(sink)[-1]
    silent(598)                                        # RADAR_SILENT_HOLD_S: kept, at the slow keep-alive only
    assert len(sent(sink)) <= 5 and not any("t-x-d-d" in x for x in sent(sink))
    silent(300)
    assert "t-x-d-d" in sent(sink)[-1]


@pytest.mark.parametrize("stamp", [1e300, -1e300, 253402300799.0, 0, -5])
@pytest.mark.parametrize("record", [{"sensor_type": "acoustic"}, {"sensor_type": "radar", "sac": 1}, {"icao24": "abc"}])
def test_an_impossible_time_reads_as_now_in_both_layers(clock, stamp, record):
    track = dict(record, _ts=stamp, lat_deg=54.7, lon_deg=25.3, _src="x")
    for cot_type in ("a-n-G-E-S", "a-n-A-C-F"):
        xml = T.track_to_cot(track, cot_type)
        assert 'start="2027-' in xml
        assert sitaware_layer.track_to_nvg_item(track, "SNGPESR--------") is not None
