"""STANAG 4609 as drones and partners send it: telemetry packets on a key for each drone, or inside an MPEG transport stream."""
import pytest

from protocols.vendors.stanag import stanag
from translator import engine

ROUTE = engine.load_routes()["stanag4609"]
ROOT = "R"


def packet(lat=54.7, lon=25.3, **tags):
    """One ST 0601 packet. tags: t59=b"RAVEN-1" (call sign), t4 (tail number), t56 (ground speed in m/s)."""
    raw = {name[1:]: value.hex() for name, value in tags.items()}
    return stanag._4609_encode_st0601({"timestamp_us": 1793717599000000, "sensor_lat_deg": lat, "sensor_lon_deg": lon, "sensor_alt_m": 500.0, "raw_tags_hex": raw})


def transport_stream(klv, pid=0x101, noise=True):
    """The packet as a private-data PES in 188-byte packets, between video packets of another PID."""
    pes = b"\x00\x00\x01\xbd" + (len(klv) + 3).to_bytes(2, "big") + b"\x80\x00\x00" + klv
    out, first = b"", True
    while pes:
        chunk, pes = pes[:184], pes[184:]
        head = bytes([0x47, (0x40 if first else 0) | pid >> 8, pid & 255])
        if len(chunk) < 184:                                                    # the adaptation field fills the last one up
            gap = 184 - len(chunk)
            body = bytes([0x30, gap - 1]) + (b"\x00" + b"\xff" * (gap - 2) if gap > 1 else b"") + chunk
        else:
            body = b"\x10" + chunk
        out += head + body
        if noise:
            out += b"\x47\x01\x00\x10" + b"\xaa" * 184
        first = False
    assert len(out) % 188 == 0
    return out


def tracks(decoder, key, data):
    return [record for _, record in engine.process(ROUTE, key, data, ROOT, {}, decoder)]


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(stanag, "_monotonic", lambda: now[0])
    return now


def test_two_drones_of_one_partner_are_two_markers(clock):
    decoder = engine.new_decoder(ROUTE)
    (a,), (b,) = (tracks(decoder, f"R/raw/stanag_4609/volatile/xx/stream/fmv/klv/v1/{name}", packet()) for name in ("RAVEN-1", "RAVEN-2"))
    assert a["uid"] != b["uid"] and a["uid"].endswith("RAVEN-1") and "/" not in a["uid"]


def test_the_packet_names_the_drone_and_says_how_fast_it_flies(clock):
    (track,) = tracks(engine.new_decoder(ROUTE), "R/raw/stanag_4609/cam7", packet(t59=b"RAVEN-1", t4=b"XX-07", t56=b"\x16"))
    assert track["uid"] == "cam7" and track["callsign"] == "RAVEN-1" and track["registration"] == "XX-07" and track["speed_ms"] == 22
    (track,) = tracks(engine.new_decoder(ROUTE), "R/raw/stanag_4609/cam7", packet(t4=b"XX-07"))
    assert track["callsign"] == "XX-07"
    (track,) = tracks(engine.new_decoder(ROUTE), "R/raw/stanag_4609/cam7", packet(t59=b"\x00\xff\n"))
    assert "callsign" not in track                                              # not text: no name is better than a broken one


def test_a_name_that_comes_only_now_and_then_is_kept(clock):
    decoder = engine.new_decoder(ROUTE)
    tracks(decoder, "R/raw/stanag_4609/cam7", packet(t59=b"RAVEN-1"))
    clock[0] += 1
    (track,) = tracks(decoder, "R/raw/stanag_4609/cam7", packet())
    assert track["callsign"] == "RAVEN-1"


def test_thirty_packets_a_second_become_two_positions(clock):
    decoder, seen = engine.new_decoder(ROUTE), 0
    for n in range(90):
        clock[0] = 1000 + n / 30
        seen += len(tracks(decoder, "R/raw/stanag_4609/a", packet())) + len(tracks(decoder, "R/raw/stanag_4609/b", packet()))
    assert 10 <= seen <= 14                                                     # 3 seconds, two drones


def test_telemetry_inside_a_transport_stream(clock):
    klv = packet(lat=54.71, t59=b"RAVEN-1" + b"-LONG" * 5, t10=b"Q" * 100)      # longer than one 188-byte packet
    decoder = engine.new_decoder(ROUTE)
    items = engine.process(ROUTE, "R/raw/stanag_4609/a/b", transport_stream(klv), ROOT, {}, decoder, specs=True)
    ((_, track, spec),) = items
    assert track["lat_deg"] == pytest.approx(54.71, abs=1e-5) and track["callsign"].startswith("RAVEN-1")


def test_a_packet_that_is_split_over_two_messages(clock):
    stream, decoder = transport_stream(packet(t10=b"Q" * 200)), engine.new_decoder(ROUTE)
    assert tracks(decoder, "R/raw/stanag_4609/a", stream[:188]) == []
    assert len(tracks(decoder, "R/raw/stanag_4609/a", stream[188:])) == 1
    assert tracks(engine.new_decoder(ROUTE), "R/raw/stanag_4609/a", stream[188:]) == []       # the end alone is nothing


def test_a_damaged_stream_gives_nothing_and_keeps_no_memory(clock):
    stream, decoder = bytearray(transport_stream(packet())), engine.new_decoder(ROUTE)
    stream[180] ^= 0xFF                                                         # in the telemetry, not in the filler before it
    assert tracks(decoder, "R/raw/stanag_4609/a", bytes(stream)) == []
    for n in range(400):                                                        # a stream that never carries telemetry
        tracks(decoder, "R/raw/stanag_4609/a", b"\x47\x01\x00\x10" + bytes([n & 255]) * 184)
    assert sum(len(b) for pids in decoder.partial.values() for b in pids.values()) < 1000


def test_a_drone_that_sends_udp_is_named_by_the_allow_list_or_by_itself(clock, monkeypatch):
    decoder = engine.new_decoder(ROUTE)
    (named,) = tracks(decoder, "groundstation1", packet(t59=b"RAVEN-1"))
    (plain,) = tracks(decoder, "192.0.2.7", packet(t59=b"RAVEN-2"))
    assert named["uid"] == "groundstation1"
    assert "RAVEN-2" in plain["uid"] and "192.0.2.7" not in str({k: v for k, v in plain.items()})      # an address is never published
    monkeypatch.setenv("STANAG4609_PORT", "46090")
    assert engine.source_kind(ROUTE) == "udp_listen"
    assert ROUTE["sources"]["udp_listen"]["bind"] == "127.0.0.1"


def test_a_partners_telemetry_is_recognised_by_itself():
    klv = packet()
    assert stanag.sniff(klv, "volatile/xx/stream/fmv/klv/v1/RAVEN-1", ROUTE) == klv
    assert stanag.sniff(klv[:20], "volatile/x", ROUTE) is None and stanag.sniff(b"\x06\x0e", "x", ROUTE) is None
    others = [r for n, r in engine.load_routes().items() if n.startswith("stanag") and n != "stanag4609"]
    assert all(stanag.sniff(klv, "volatile/x", r) is None for r in others)
