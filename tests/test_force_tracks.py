"""TAK users as force tracks: the NFFI and FFI messages, and the sink that sends them to SitaWare's IP1 Client."""

from __future__ import annotations

import re
import socket
import threading
import time

import pytest
from defusedxml import ElementTree as ET

from layers.vendors.sitaware import force_tracks as force

USER = {"uid": "ANDROID-7e82", "callsign": "Alpha (1)", "lat_deg": 54.76, "lon_deg": 25.26, "alt_m": 120.0, "heading_deg": 370, "speed_ms": 10,
        "cot_type": "a-f-G-U-C", "tak_role": "Medic", "tak_team": "Cyan", "tak_platform": "ATAK-CIV", "cot_time_epoch_s": 1791885326.0}
SENDER = force.Sender(system="TAK-1", country="XXX")
NFFI = "{urn:nato:fft:protocols:nffi13}"


def body(framed: bytes) -> ET:
    assert int.from_bytes(framed[14:16], "big") == len(framed) - 16
    return ET.fromstring(framed[16:])


def test_a_tak_user_is_one_nffi_track_behind_the_ip1_header():
    framed = force.nffi(USER, SENDER)
    assert framed[:4] == b"\x04\x00\x00\x00" and int.from_bytes(framed[4:8], "big") == 1791885326 and framed[8:14] == b"\x00\x00\x00\x00\x01\x00"
    root = body(framed)
    assert root.tag == NFFI + "NFFIMessage"
    text = {item.tag.removeprefix(NFFI): item.text for item in root.iter()}
    assert (text["country"], text["system"], text["subsystem"], text["transponderId"]) == ("XXX", "TAK-1", "TAK", "ANDROID-7e82")
    assert (text["dateTime"], text["latitude"], text["longitude"], text["altitude"]) == ("20261013095526", "54.76", "25.26", "120.0")
    assert (text["bearing"], text["speed"]) == ("10.0", "36.0")                          # degrees in 0-360, km/h
    assert (text["unitSymbol"], text["unitShortName"], text["remarks"]) == ("SFGPUSM----A---", "Alpha -1-", "Cyan Medic")


def test_nffi_1_4_has_its_own_namespace():
    assert body(force.nffi(USER, force.Sender(system="TAK-1", version="1.4"))).tag == "{urn:nato:fft:protocols:nffi14}NFFIMessage"


def test_a_tak_user_is_one_ffi_message_behind_its_own_header_type():
    framed = force.ffi(USER, SENDER)
    assert framed[:4] == b"\x14\x00\x00\x00"
    root = body(framed)
    assert root.tag == "{urn:nato:mtf:app-11(d):1:ffi}FriendlyForceInformation"
    track = root.find("TrackInformation")
    assert track.find("TrackSource/System").text == "TAK-1" and track.find("TrackSource/TransponderId").text == "ANDROID-7e82"
    where = track.find("TrackPositionalData/Location")
    assert (where.find("LatitudeDegrees").text, where.find("LatitudeMinutes04DecimalPlaces").text) == ("54", "45.600")
    assert (where.find("LongitudeDegrees").text, where.find("LongitudeMinutes04DecimalPlaces").text) == ("025", "15.600")
    ident = track.find("TrackIdentificationData")
    assert (ident.find("UnitSymbol").text, ident.find("SymbolStandard").text) == ("SFGPUSM----A---", "APP-6(B)")


def test_ffi_minutes_never_read_sixty():
    text = force.ffi(dict(USER, lat_deg=54.9999999, lon_deg=-25.9999999), SENDER).decode("utf-8", "replace")
    assert "<LatitudeDegrees>55</LatitudeDegrees><LatitudeMinutes04DecimalPlaces>00.000<" in text and "<LongitudeDegrees>026<" in text


def test_ffi_can_carry_the_numeric_person_symbol():
    ident = body(force.ffi(USER, force.Sender(system="TAK-1", symbols="APP-6(D)"))).find("TrackInformation/TrackIdentificationData")
    assert re.fullmatch(r"\d{20}", ident.find("UnitSymbol").text) and ident.find("SymbolStandard").text == "APP-6(D)"


@pytest.mark.parametrize("cot_type,symbol", [("a-f-G-U-C", "SFGPUCI----A---"), ("a-f-A-C-F", "SFAP-----------"), ("a-f-S-X", "SFSP-----------")])
def test_a_user_without_a_role_is_infantry_on_land_and_a_plain_friend_elsewhere(cot_type, symbol):
    assert force.unit_symbol(dict(USER, tak_role=None, cot_type=cot_type)) == symbol


def test_an_emergency_is_the_alert_before_the_remark():
    status = body(force.nffi(dict(USER, emergency_str="911 Alert"), SENDER)).find(".//" + NFFI + "operStatusData")
    assert [item.tag.removeprefix(NFFI) for item in status] == ["alert", "remarks"]
    assert status[0].text == "true" and status[1].text.startswith("EMERGENCY 911 ALERT")


@pytest.mark.parametrize("build", [force.nffi, force.ffi])
@pytest.mark.parametrize("change", [{"tak_platform": None, "tak_role": None, "tak_team": None}, {"lat_deg": 0.0, "lon_deg": 0.0}, {"lat_deg": None},
                                    {"lat_deg": 91}, {"uid": ""}, {"lat_deg": float("nan")}])
def test_a_placed_marker_or_a_user_without_a_position_is_no_force_track(build, change):
    assert build(dict(USER, **change), SENDER) is None


@pytest.mark.parametrize("build", [force.nffi, force.ffi])
def test_what_a_user_types_cannot_break_the_message(build):
    root = body(build(dict(USER, callsign="<x>&\x00\ud800'\"" * 9, uid="A'B<>&", cot_time_epoch_s=1e300, speed_ms=float("inf")), SENDER))
    assert "x" in "".join(root.itertext())


# --- the sink ---

class Ip1Client:
    """SitaWare's IP1 Client: waits on a port and takes the messages."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port, self.connections, self.received = self.server.getsockname()[1], [], []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                sock = self.server.accept()[0]
            except OSError:
                return
            self.connections.append(sock)
            messages: list = []
            self.received.append(messages)
            threading.Thread(target=self._read, args=(sock, messages), daemon=True).start()

    def _read(self, sock, messages):
        data = b""
        while True:
            try:
                chunk = sock.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            data += chunk
            while len(data) >= 16 and len(data) >= 16 + int.from_bytes(data[14:16], "big"):
                end = 16 + int.from_bytes(data[14:16], "big")
                messages.append(data[:end])
                data = data[end:]

    def close(self):
        self.server.close()
        for sock in self.connections:
            sock.close()


def wait(check, what, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("timed out waiting for " + what)


@pytest.fixture
def rig():
    from translator.c2.force import ForceSink
    client, sinks = Ip1Client(), []

    def make(**settings):
        settings = {"refresh_s": 60, "reconnect_s": 0.1, **settings}
        sinks.append(ForceSink("nffi", SENDER, [("127.0.0.1", client.port)], **settings))
        return sinks[-1]

    yield client, make
    for sink in sinks:
        sink.close()
    client.close()


TOPIC = "land/cot/friendly/eud"


def test_a_user_reaches_the_client_at_once_and_a_later_client_gets_the_whole_table(rig):
    client, make = rig
    sink = make()
    wait(lambda: client.received, "the connection")
    sink.offer(TOPIC, USER)
    sink.offer(TOPIC, dict(USER, uid="ANDROID-2"))
    wait(lambda: len(client.received[0]) == 2, "both users", 2)
    client.connections[0].shutdown(socket.SHUT_RDWR)                    # SitaWare was restarted
    wait(lambda: len(client.received) == 2 and len(client.received[1]) == 2, "the table on the new connection")


def test_every_user_is_sent_again_after_a_while(rig):
    client, make = rig
    sink = make(refresh_s=0.2)
    sink.offer(TOPIC, USER)
    wait(lambda: client.received and len(client.received[0]) >= 3, "the refresh")


def test_a_standing_user_is_sent_on_change_and_otherwise_only_as_a_keepalive(rig):
    client, make = rig
    sink = make(refresh_s=0.05, keepalive_s=1.0)
    standing = dict(USER, speed_ms=0.0)
    wait(lambda: client.received, "the connection")
    for number in range(6):                                             # reports that differ only in their time
        sink.offer(TOPIC, dict(standing, cot_time_epoch_s=1791885326.0 + number))
        time.sleep(0.05)
    assert len(client.received[0]) == 1
    sink.offer(TOPIC, dict(standing, lat_deg=54.8))                     # what a user sees changed: at once
    wait(lambda: len(client.received[0]) == 2, "the change", 0.5)
    wait(lambda: len(client.received[0]) == 3, "the keep-alive", 2)
    time.sleep(0.3)
    assert len(client.received[0]) == 3
    client.connections[0].shutdown(socket.SHUT_RDWR)
    wait(lambda: len(client.received) == 2 and len(client.received[1]) == 1, "the standing user on a new connection", 0.8)


def test_the_direct_keepalive_is_60_s_and_zero_sends_every_report(rig):
    client, make = rig
    assert make().keepalive_s == 60
    every = make(keepalive_s=0)
    standing = dict(USER, speed_ms=0.0)
    every.offer(TOPIC, standing)
    every.offer(TOPIC, standing)
    assert every.reports == 2


def test_only_friendly_tak_users_are_sent_and_a_delete_or_silence_ends_them(rig):
    client, make = rig
    sink = make(stale_s=0.5)
    sink.offer("land/cot/hostile/eud", USER)
    sink.offer(TOPIC, {"uid": "MARKER-1", "lat_deg": 54.0, "lon_deg": 25.0})
    assert sink.table == {}
    sink.offer(TOPIC, USER)
    sink.offer(TOPIC, dict(USER, uid="ANDROID-2"))
    sink.offer(TOPIC, {"uid": "ANDROID-2", "_delete": True})
    assert list(sink.table) == ["ANDROID-7e82"]
    time.sleep(0.6)
    assert sink.due(0)[1] == []                                         # not reported for stale_s: no longer sent


def test_a_client_that_does_not_read_does_not_hold_up_the_source(rig):
    client, make = rig
    stuck = socket.create_server(("127.0.0.1", 0))                      # accepts nothing, reads nothing
    from translator.c2.force import ForceSink
    sink = ForceSink("ffi", SENDER, [stuck.getsockname()], refresh_s=0.01)
    try:
        started = time.time()
        for number in range(3000):
            sink.offer(TOPIC, dict(USER, uid="U-{}".format(number % 300)))
        assert time.time() - started < 5
    finally:
        sink.close()
        stuck.close()


def test_the_sink_refuses_settings_it_cannot_use():
    from translator.c2.force import ForceSink
    with pytest.raises(SystemExit):
        ForceSink("nffi", SENDER, [])
    with pytest.raises(SystemExit):
        ForceSink("nffi", force.Sender(system="TAK-1", version="2.0"), [("127.0.0.1", 9)])


def test_an_nffi_message_leaves_the_names_of_other_documents_alone():
    """The NVG feed is written in another thread: a default namespace registered here would change its names."""
    from xml.etree import ElementTree
    before = dict(ElementTree._namespace_map)
    message = force.nffi(USER, force.Sender("TAK"))
    assert ElementTree._namespace_map == before
    assert b'<NFFIMessage xmlns="urn:nato:fft:protocols:nffi13"><track><positionalData' in message
