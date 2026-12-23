"""Direct mode (direct.py): routes and C2 systems straight to TAK Server and SitaWare HQ, no Zenoh.

Everything here runs against local fakes on 127.0.0.1: a fake TAK Server (plain TCP, and TLS that requires a client certificate made by a
throwaway CA in the test), a fake SitaWare NVG export over HTTP, and the NVG feed read over HTTP. The direct-mode process runs with an import
hook that refuses `zenoh`, so every end-to-end test here also shows that nothing on its path loads Zenoh."""

from __future__ import annotations

import base64
import json
import os
import re
import pathlib
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from defusedxml import ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PYTHONPATH = os.pathsep.join(str(ROOT / part) for part in (".", "control", "generated"))      # ROOT is the root of this repository
NVG_NS = "{https://tide.act.nato.int/schemas/2012/10/nvg}"
BLOCK_ZENOH = """
import sys
class _NoZenoh:
    def find_spec(self, name, path=None, target=None):
        if name == "zenoh" or name.startswith("zenoh."):
            raise ImportError("BLOCKED: direct mode imported " + name)
sys.meta_path.insert(0, _NoZenoh())
try:
    import zenoh
except ImportError:
    pass
else:
    raise SystemExit("the zenoh blocker does not work")
"""


def free_port(kind=socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_for(check, timeout=15.0, what="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            value = check()
        except OSError:                     # the child has not bound its port yet: refused counts as "not yet", not as a failure
            value = None
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("timed out waiting for " + (what() if callable(what) else what))


class FakeTak:
    """A TAK Server stand-in: accepts clients, keeps what each sent, forwards a client's bytes to the other clients (TAK Server shares a
    client's CoT with its other subscribers, so CoT sent by direct mode comes back on its reading connection), and can send CoT to all."""

    def __init__(self, context: ssl.SSLContext | None = None):
        self.context = context
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self.clients: list = []
        self.received: dict = {}
        self.peer_certs: list = []
        self.lock = threading.Lock()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            if self.context is not None:
                try:
                    conn = self.context.wrap_socket(conn, server_side=True)
                    self.peer_certs.append(conn.getpeercert())
                except (ssl.SSLError, OSError):
                    conn.close()
                    continue
            with self.lock:
                self.clients.append(conn)
                self.received[conn] = bytearray()
            threading.Thread(target=self._read, args=(conn,), daemon=True).start()

    def _read(self, conn):
        while True:
            try:
                data = conn.recv(65536)
            except OSError:
                data = b""
            if not data:                             # gone: nothing more is sent to it, or Windows refuses the write
                with self.lock:
                    self.clients.remove(conn)
                conn.close()
                return
            with self.lock:
                self.received[conn].extend(data)
                others = [c for c in self.clients if c is not conn]
            for other in others:
                try:
                    other.sendall(data)
                except OSError:
                    pass

    def sent_by_clients(self) -> bytes:
        with self.lock:
            return b"".join(bytes(data) for data in self.received.values())

    def send_all(self, data: bytes):
        with self.lock:
            clients = list(self.clients)
        for conn in clients:
            conn.sendall(data)

    def close(self):
        self.server.close()
        with self.lock:
            for conn in self.clients:
                try:
                    conn.close()
                except OSError:
                    pass


class Direct:
    """direct.py in a child process with Zenoh blocked; its output is collected."""

    def __init__(self, args: list[str], env: dict):
        code = BLOCK_ZENOH + "import runpy\nsys.argv = ['direct.py'] + {!r}\nrunpy.run_path({!r}, run_name='__main__')\n".format(
            args, str(ROOT / "direct.py"))
        full_env = {key: value for key, value in os.environ.items() if not key.startswith(("TAK_", "SITAWARE_", "DIRECT_", "TRANSLATOR_"))}
        full_env.update(env, PYTHONPATH=PYTHONPATH, PYTHONUNBUFFERED="1")
        self.proc = subprocess.Popen([sys.executable, "-c", code], cwd=str(ROOT), env=full_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.lines: list[str] = []
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        for line in self.proc.stdout:
            self.lines.append(line.decode("utf-8", "replace"))

    @property
    def output(self) -> str:
        return "".join(self.lines)

    def stop(self) -> str:
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(5)
        time.sleep(0.2)
        return self.output


@pytest.fixture
def started():
    runs = []

    def start(args, env):
        run = Direct(args, env)
        runs.append(run)
        return run

    yield start
    for run in runs:
        output = run.stop()
        assert "BLOCKED" not in output, output
        assert "Traceback" not in output, output


def get_feed(port: int, auth: tuple[str, str] | None = None) -> tuple[int, bytes]:
    request = urllib.request.Request("http://127.0.0.1:{}/nvg".format(port))
    if auth:
        request.add_header("Authorization", "Basic " + base64.b64encode("{}:{}".format(*auth).encode()).decode())
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except OSError:
        return 0, b""


def feed_points(body: bytes) -> list[dict]:
    if not body:
        return []
    return [dict(element.attrib) for element in ET.fromstring(body) if element.tag == NVG_NS + "point"]


def cot_event(uid: str, cot_type: str, lat: float, lon: float, callsign: str) -> bytes:
    now = datetime.now(timezone.utc)
    stamp = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S.000Z")   # noqa: E731
    return ('<?xml version="1.0" encoding="UTF-8"?><event version="2.0" uid="{}" type="{}" how="m-g" time="{}" start="{}" stale="{}">'
            '<point lat="{}" lon="{}" hae="0" ce="10" le="10"/><detail><contact callsign="{}"/></detail></event>').format(
        uid, cot_type, stamp(now), stamp(now), stamp(now + timedelta(minutes=5)), lat, lon, callsign).encode()


# --- in-process pieces ---

def test_key_matching_follows_zenoh_wildcards():
    from translator.c2 import first_match, key_matches
    assert key_matches("land/**/hostile/unit/**", "land/ingest/hostile/unit")
    assert key_matches("land/**/hostile/unit/**", "land/a/b/hostile/unit/x/y")
    assert not key_matches("land/**/hostile/unit/**", "air/ingest/hostile/unit")
    assert key_matches("land/*/radar/*/radar/**", "land/src/radar/friendly/radar")
    assert not key_matches("land/*/radar/*/radar/**", "land/radar/friendly/radar")
    from layers.vendors.tak.tak_layer import _TOPIC_COT
    assert first_match(_TOPIC_COT, "sea/ais/unknown/vessel") == "sea/**/unknown/vessel/**"


def test_tak_stream_is_cut_into_whole_events_unchanged():
    from protocols.vendors.tak.cot import split_frames as split_events
    one, two = cot_event("A", "a-f-G", 54.0, 25.0, "a"), cot_event("B", "a-f-G", 54.1, 25.1, "b")
    buffer = bytearray(one + two[:40])
    frames = split_events(buffer)
    assert frames == [one[one.index(b"<event"):]]
    buffer.extend(two[40:])
    assert split_events(buffer) == [two[two.index(b"<event"):]]
    assert split_events(bytearray(b"noise" * 100)) == []


def test_fanout_stamps_the_source_c2_and_each_sink_drops_its_own_echo():
    from translator.c2 import Fanout
    from translator.c2.tak import TakSink

    class Sender:
        def __init__(self):
            self.sent = []

        def send(self, xml):
            self.sent.append(xml)

        def close(self):
            pass

    sender = Sender()
    sink = TakSink([], sender=sender)
    record = {"uid": "U1", "lat_deg": 54.0, "lon_deg": 25.0, "_ts": time.time()}
    Fanout([sink], "direct", ingress="tak_server").deliver("direct/land/x/hostile/unit", dict(record))
    assert sender.sent == []                                             # from TAK: never back to TAK
    Fanout([sink], "direct").deliver("direct/land/x/hostile/unit", dict(record))
    assert len(sender.sent) == 1 and 'type="a-h-G-U-C' in sender.sent[0]
    Fanout([sink], "direct").deliver("direct/land/x/hostile/unit", {"uid": "U1", "_delete": True})
    assert 'type="t-x-d-d"' in sender.sent[-1]


@pytest.mark.skipif(os.name != "posix", reason="Windows has no owner mode")
def test_export_url_file_must_be_private(tmp_path):
    from translator.c2.sitaware import read_export_url
    path = tmp_path / "url"
    path.write_text("http://192.0.2.10/export/" + secrets.token_hex(8) + "\n")
    os.chmod(path, 0o644)
    with pytest.raises(SystemExit) as refused:
        read_export_url(str(path))
    assert "192.0.2.10" not in str(refused.value)
    os.chmod(path, 0o600)
    assert read_export_url(str(path)).startswith("http://192.0.2.10/")


_POLYGON = {"type": "Polygon", "coordinates": [[[25, 54], [25.2, 54.1], [25.1, 54.4], [25, 54]]]}
_LINE = {"type": "LineString", "coordinates": [[25, 54], [25.2, 54.1]]}
_LINES = {"type": "MultiLineString", "coordinates": [_LINE["coordinates"], [[26, 54], [26.2, 54.1]]]}
_COLOURS = {"shape_stroke": "#ff0000", "shape_fill": "#00ff00", "shape_stroke_width": 3, "shape_fill_opacity": .3}
NVG_ITEMS = {      # what we draw: topic, track, the NVG elements expected
    "hostile unit": ("land/ingest/hostile/unit", {"callsign": "A <&> \"x\" \u0104"}, {"point"}),
    "TAK user": ("land/tak/friendly/unit", {"_ingress": "tak_server", "callsign": "ALPHA"}, {"point"}),
    "aircraft": ("air/x/civ/aircraft", {"icao24": "4ca7b1", "geo_alt_m": 9000, "speed_ms": 200, "heading_deg": 90}, {"point"}),
    "drone": ("air/x/remote_id/unknown/uav", {"target_type": "uas", "uas_serial": "SN-1", "alt_m": 120, "alt_agl_m": 80}, {"point"}),
    "vessel": ("sea/x/neutral/vessel", {"mmsi": "277000001", "speed_ms": 5, "heading_deg": 10}, {"point"}),
    "radar": ("land/x/friendly/radar/a/b", {"msg_type": "north_marker", "sensor_type": "radar", "sac": 7, "sic": 9, "rotation_s": 4}, {"point"}),
    "drawn area": ("land/x/unknown/overlay", {"geometry": _POLYGON, "shape_style": "overlay", **_COLOURS}, {"polygon"}),
    "drawn line": ("land/x/unknown/overlay", {"geometry": _LINE, "shape_style": "overlay", **_COLOURS}, {"polyline"}),
    "drawn circle": ("land/x/unknown/overlay", {"geometry": {"type": "Circle", "center": [25.3, 54.7], "radius_km": 5}, "shape_style": "overlay"}, {"point", "circle"}),
    "zone": ("land/x/neutral/zone", {"geometry": _POLYGON}, {"polygon"}),
    "border": ("land/x/neutral/zone", {"geometry": _LINES, "shape_style": "border"}, {"polyline"}),
    "trail": ("air/x/trail/y", {"geometry": _LINE, "shape_style": "trail"}, {"polyline"}),
}


@pytest.mark.parametrize("name", NVG_ITEMS)
def test_every_kind_of_item_is_valid_nvg_2_0(name):
    """Only when NVG_XSD names nvg.2.0.xsd (never copied here) and lxml is installed. The schema lets an unknown attribute pass, so each one we
    write must also be declared there."""
    xsd = pathlib.Path(os.environ.get("NVG_XSD", "/nonexistent/nvg.2.0.xsd"))
    if not xsd.exists():
        pytest.skip("NVG 2.0 schema not available (set NVG_XSD)")
    lxml_etree = pytest.importorskip("lxml.etree")
    from translator.c2.sitaware import NvgSink
    topic, track, elements = NVG_ITEMS[name]
    sink = NvgSink(port=0, allow_anonymous=True)
    try:
        sink.offer(topic, {"uid": "TEST-1", "lat_deg": 54.1, "lon_deg": 25.2, "_ts": time.time(), **track})
        document, _ = sink.cache.document()
    finally:
        sink.close()
    tree = lxml_etree.fromstring(document)
    assert {lxml_etree.QName(item).localname for item in tree} == elements
    schema = lxml_etree.XMLSchema(lxml_etree.parse(str(xsd)))
    assert schema.validate(tree), [str(e.message)[:160] for e in schema.error_log][:3]
    declared = {a.get("name") for part in xsd.parent.glob("nvg.*.xsd") for a in lxml_etree.parse(str(part)).iter("{http://www.w3.org/2001/XMLSchema}attribute")}
    assert {name for item in tree.iter() if isinstance(item.tag, str) for name in item.attrib} <= declared


def test_direct_mode_never_imports_zenoh():
    """The direct-mode modules, the engine, its checks and a socket source built through the engine, with an import hook that refuses Zenoh."""
    code = BLOCK_ZENOH + """
from translator import direct, engine
from translator.c2 import IO, Fanout, tak, sitaware
routes = engine.load_routes()
name, route, kind = direct.socket_route(routes, "generic_json@udp_listen:9")
engine.TcpSource(Fanout([], "direct"), name, route, "direct", IO, kind)
tak.TakSource(direct.without_raw_views(routes["cot"]), "direct", Fanout([], "direct"), IO, [("127.0.0.1", 9)])
sitaware.NvgExportSource(direct.without_raw_views(routes["nvg"]), "direct", Fanout([], "direct"), IO, "https://192.0.2.10/x")
for name in routes:                                     # every route's checks and transforms build without Zenoh
    engine.make_stages(routes[name].get("stages", []), "direct", None, IO["subscribe"])
    engine.make_transforms(routes[name].get("transforms", []), "direct", None)
from translator import checks
checks.is_own_force_track({"source_system": "x"})       # reads the topic root through fabric.py
print("zenoh loaded:", any(m == "zenoh" or m.startswith("zenoh.") for m in sys.modules))
"""
    result = subprocess.run([sys.executable, "-c", code], cwd=str(ROOT), env=dict({k: v for k, v in os.environ.items() if not k.startswith("TRANSLATOR_")}, PYTHONPATH=PYTHONPATH),
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "zenoh loaded: False" in result.stdout


# --- end to end against local fakes ---

def test_socket_track_reaches_tak_and_the_nvg_feed_and_tak_cot_reaches_the_feed_only(started):
    tak = FakeTak()
    feed_port, json_port = free_port(), free_port()
    user, password = "feed-user", secrets.token_hex(8)
    run = started(["generic_json@tcp_listen:{}".format(json_port), "--to", "tak,sitaware", "--from", "tak"], {
        "TAK_HOST": "127.0.0.1", "TAK_PORT": str(tak.port), "TAK_TLS": "0",
        "SITAWARE_HQ_NVG_PORT": str(feed_port), "SITAWARE_HQ_NVG_USER": user, "SITAWARE_HQ_NVG_PASS": password,
    })
    try:
        wait_for(lambda: len(tak.clients) >= 1 and get_feed(feed_port)[0] == 401, what=lambda: "TAK connection and the NVG feed\n" + run.output)
        wait_for(lambda: socket.create_connection(("127.0.0.1", json_port), timeout=1).close() or True, what="the JSON listener")
        with socket.create_connection(("127.0.0.1", json_port), timeout=5) as sock:
            sock.sendall(json.dumps({"id": "T1", "lat": 54.1, "lon": 25.2, "dimension": "land", "affiliation": "hostile",
                                     "label": "HOSTILE-1"}).encode())
        wait_for(lambda: b"INGEST-127.0.0.1:T1" in tak.sent_by_clients(), what=lambda: "CoT for the socket track at TAK\n" + run.output)
        assert b'type="a-h-G-U-C' in tak.sent_by_clients()
        assert b"fabric-export" in tak.sent_by_clients()                     # marked, so TAK's reflection is not read back

        assert get_feed(feed_port)[0] == 401                                  # the feed asks for its credentials
        assert get_feed(feed_port, (user, "wrong"))[0] == 401
        status, body = wait_for(lambda: (lambda r: r if b"INGEST-127.0.0.1:T1" in r[1] else None)(get_feed(feed_port, (user, password))),
                                what="the socket track in the NVG feed")
        assert status == 200

        wait_for(lambda: len(tak.clients) >= 2, what=lambda: "the TAK reading connection\n" + run.output)
        tak.send_all(cot_event("TAK-USER-1", "a-f-G-U-C", 54.2, 25.3, "ALPHA"))
        wait_for(lambda: b"TAK-USER-1" in get_feed(feed_port, (user, password))[1], what=lambda: "TAK CoT in the NVG feed\n" + run.output)
        time.sleep(1.5)
        assert b"TAK-USER-1" not in tak.sent_by_clients()                     # never sent back to TAK
        points = feed_points(get_feed(feed_port, (user, password))[1])
        assert len([p for p in points if re.search("INGEST-127.0.0.1(:|%3A)T1", p.get("uri", ""))]) == 1  # TAK's reflection of our own CoT did not come back as a copy
        assert any(p.get("label") == "ALPHA" or "TAK-USER-1" in p.get("uri", "") for p in points)
    finally:
        tak.close()
    assert password not in run.output


def _openssl(*args, cwd):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def throwaway_pki(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("openssl is not installed")
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "1", "-subj", "/CN=test-ca",
             "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
             "-addext", "subjectKeyIdentifier=hash", cwd=tmp_path)
    for name, ext in (("server", "subjectAltName=DNS:localhost,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n"),
                      ("client", "extendedKeyUsage=clientAuth\n")):
        (tmp_path / (name + ".ext")).write_text("basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                                                "authorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n" + ext)
        _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", name + ".key", "-out", name + ".csr", "-subj", "/CN=" + name, cwd=tmp_path)
        _openssl("x509", "-req", "-in", name + ".csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", name + ".pem",
                 "-days", "1", "-extfile", name + ".ext", cwd=tmp_path)
    return tmp_path


def test_tak_over_tls_with_a_client_certificate(started, throwaway_pki):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(throwaway_pki / "server.pem"), str(throwaway_pki / "server.key"))
    context.load_verify_locations(str(throwaway_pki / "ca.pem"))
    context.verify_mode = ssl.CERT_REQUIRED                                   # as TAK Server's streaming port: no certificate, no session
    tak = FakeTak(context)
    udp_port = free_port(socket.SOCK_DGRAM)
    run = started(["generic_json@udp_listen:{}".format(udp_port), "--to", "tak"], {
        "TAK_HOST": "127.0.0.1", "TAK_PORT": str(tak.port), "TAK_TLS": "1", "TAK_TLS_SERVER_NAME": "localhost",
        "TAK_CERT": str(throwaway_pki / "client.pem"), "TAK_KEY": str(throwaway_pki / "client.key"), "TAK_CA": str(throwaway_pki / "ca.pem"),
    })
    try:
        wait_for(lambda: tak.clients, what=lambda: "a TLS client\n" + run.output)
        assert dict(item[0] for item in tak.peer_certs[0]["subject"])["commonName"] == "client"
        payload = json.dumps({"id": "TLS-1", "lat": 54.5, "lon": 25.5, "dimension": "land", "affiliation": "hostile"}).encode()

        def sent():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.sendto(payload, ("127.0.0.1", udp_port))
            return b"INGEST-127.0.0.1:TLS-1" in tak.sent_by_clients()

        wait_for(sent, what=lambda: "CoT over TLS\n" + run.output)
    finally:
        tak.close()


class FakeExport:
    """A SitaWare NVG export at a secret path; `body` or `status` says what the next poll gets."""

    def __init__(self):
        self.token = secrets.token_hex(16)
        self.body, self.status, self.polls = b"", 200, 0
        export = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                export.polls += 1
                if self.path != "/export/" + export.token:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(export.status)
                self.send_header("Content-Type", "application/xml")
                body = export.body if export.status == 200 else b"error"
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:{}/export/{}".format(self.server.server_address[1], self.token)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def nvg_document(*points: tuple[str, str]) -> bytes:
    items = "".join('<point uri="{}" label="{}" symbol="2525b:SFGPUCI----D---" x="25.3" y="54.3"/>'.format(uri, label) for uri, label in points)
    return '<nvg xmlns="https://tide.act.nato.int/schemas/2012/10/nvg" version="2.0.2">{}</nvg>'.format(items).encode()


def test_sitaware_export_reaches_tak_not_the_feed_and_a_vanished_object_is_retracted(started, tmp_path):
    tak, export = FakeTak(), FakeExport()
    export.body = nvg_document(("unit-1", "BRAVO"), ("urn:efdi:ECHO-1", "ECHO"))
    url_file = tmp_path / "export-url"
    url_file.write_text(export.url)
    os.chmod(url_file, 0o600)
    feed_port = free_port()
    run = started(["--to", "tak,sitaware", "--from", "sitaware"], {
        "TAK_HOST": "127.0.0.1", "TAK_PORT": str(tak.port), "TAK_TLS": "0",
        "SITAWARE_HQ_NVG_PORT": str(feed_port), "SITAWARE_HQ_NVG_ALLOW_ANONYMOUS": "1",
        "SITAWARE_NVG_EXPORT_URL_FILE": str(url_file), "SITAWARE_NVG_ALLOW_INSECURE_HTTP": "1", "SITAWARE_NVG_POLL_S": "2",
    })
    try:
        wait_for(lambda: b"UNIT-1" in tak.sent_by_clients().upper(), what=lambda: "the SitaWare object at TAK\n" + run.output)
        sent = tak.sent_by_clients().upper()                                  # tak_layer writes the marker uid in capitals
        assert b"BRAVO" in sent and b'TYPE="A-F-G-U-C' in sent
        assert b"ECHO" not in sent                                            # urn:efdi: is what we served SitaWare: not taken back
        status, body = get_feed(feed_port)
        assert status == 200 and b"BRAVO" not in body and b"unit-1" not in body   # never served back to SitaWare

        export.status = 500                                                   # a failed read is not an empty map
        polls = export.polls
        wait_for(lambda: export.polls >= polls + 2, what="two failed polls")
        assert b"t-x-d-d" not in tak.sent_by_clients()

        export.status, export.body = 200, nvg_document()                      # a real, empty snapshot: the object is gone
        wait_for(lambda: b"t-x-d-d" in tak.sent_by_clients(), what=lambda: "the retraction at TAK\n" + run.output)
        delete = tak.sent_by_clients().split(b'type="t-x-d-d"')[0].rsplit(b"<event", 1)[-1]
        assert b"UNIT-1" in delete.upper()
    finally:
        tak.close()
        export.close()
    output = run.stop()
    assert export.token not in output                                          # the export URL is a password
    assert "HTTP 500" in output


# --- TAK Server and SitaWare, both ways: what the TAK-to-SW bridge is ---

def tak_user(uid: str, callsign: str, extra: str = "") -> bytes:
    return cot_event(uid, "a-f-G-U-C", 54.2, 25.3, callsign).replace(
        b"</detail>", ('<takv platform="ATAK-CIV" device="PHONE"/><__group name="Cyan" role="Medic"/>' + extra + "</detail>").encode())


def tak_drawing(uid: str) -> bytes:
    points = "".join('<link point="{},{}"/>'.format(*point) for point in ((54.0, 25.0), (54.1, 25.2), (54.4, 25.1), (54.0, 25.0)))
    return cot_event(uid, "u-d-f", 54.1, 25.1, "AREA").replace(b"</detail>", points.encode() + b'<strokeColor value="-65536"/></detail>')


def tak_delete(uid: str) -> bytes:
    return cot_event("DEL-" + uid, "t-x-d-d", 0, 0, "").replace(b"</detail>", '<link uid="{}" relation="none" type="none"/></detail>'.format(uid).encode())


def tak_alarm(uid: str, cancel: bool = False) -> bytes:
    marker = '<emergency cancel="true">A</emergency>' if cancel else '<emergency type="911 Alert">A</emergency>'
    return cot_event(uid + "-9-1-1", "b-a-o-can" if cancel else "b-a-o-tbl", 54.2, 25.3, "A").replace(
        b"</detail>", ('<link uid="{}" relation="p-p" type="a-f-G-U-C"/>'.format(uid) + marker + "</detail>").encode())


class FakeIp1:
    """SitaWare's IP1 Client: it waits on a port; every connection's bytes are kept."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port, self.data = self.server.getsockname()[1], bytearray()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                sock = self.server.accept()[0]
            except OSError:
                return
            threading.Thread(target=self._read, args=(sock,), daemon=True).start()

    def _read(self, sock):
        while chunk := sock.recv(65536):
            self.data.extend(chunk)

    def close(self):
        self.server.close()


@pytest.mark.parametrize("message", ["nffi", "ffi"])
def test_tak_to_sitaware_users_as_force_tracks_the_rest_in_the_feed(started, tmp_path, message):
    tak, ip1, feed_port = FakeTak(), FakeIp1(), free_port()
    env = {"TAK_HOST": "127.0.0.1", "TAK_PORT": str(tak.port), "TAK_TLS": "0", "TAK_COT_RECONNECT_S": "1", "TAK_REPEAT_S": "1",
           "SITAWARE_HQ_NVG_PORT": str(feed_port), "SITAWARE_HQ_NVG_ALLOW_ANONYMOUS": "1", "SITAWARE_HQ_NVG_STALE_S": "3",
           "SITAWARE_FORCE_CONNECT": "127.0.0.1:{}".format(ip1.port), "SITAWARE_FORCE_RECONNECT_S": "1", "POD_STATE_DIR": str(tmp_path)}
    args = ["--from", "tak", "--to", "sitaware," + message]

    def feed():
        return get_feed(feed_port)[1]

    run = started(args, env)
    try:
        wait_for(lambda: tak.clients and get_feed(feed_port)[0] == 200, what=lambda: "the start\n" + run.output)
        tak.send_all(tak_user("ANDROID-1", "ALPHA") + cot_event("MARK-1", "a-h-G-U-C", 54.3, 25.4, "TANK") + tak_drawing("DRAW-1"))
        wait_for(lambda: b"ANDROID-1" in ip1.data, what=lambda: "the user as a force track\n" + run.output)
        wait_for(lambda: b"TANK" in feed() and b"AREA" in feed(), what=lambda: "the marker and the drawing in the feed\n" + run.output)
        assert b"ALPHA" not in feed() and b"TANK" not in ip1.data and b"AREA" not in ip1.data
        assert ip1.data[0] == (0x04 if message == "nffi" else 0x14)

        if message == "nffi":
            tak.send_all(tak_alarm("ANDROID-1"))                              # shown now, not at the user's next position
            wait_for(lambda: b"EMERGENCY 911 ALERT" in ip1.data, what=lambda: "the emergency\n" + run.output)
            ip1.data.clear()
            tak.send_all(tak_alarm("ANDROID-1", cancel=True))
            wait_for(lambda: b"ANDROID-1" in ip1.data, what=lambda: "the cancelled emergency\n" + run.output)
            assert b"EMERGENCY" not in ip1.data

        time.sleep(4)                                                         # TAK says a marker once; the feed forgets after 3 s here
        assert b"TANK" in feed() and b"AREA" in feed(), run.output
        run.stop()
        run = started(args, env)                                              # TAK Server does not send them again after a restart
        wait_for(lambda: b"TANK" in feed() and b"AREA" in feed(), what=lambda: "both after a restart\n" + run.output)

        wait_for(lambda: tak.clients, what="the reading connection")
        time.sleep(1)
        tak.send_all(tak_delete("MARK-1") + tak_delete("DRAW-1"))
        wait_for(lambda: b"TANK" not in feed() and b"AREA" not in feed(), what=lambda: "both deleted\n" + run.output)
        time.sleep(2)
        assert b"TANK" not in feed()                                          # and not repeated
    finally:
        tak.close()
        ip1.close()


@pytest.mark.parametrize("to,connect,reason", [("nffi", "", "SITAWARE_FORCE_CONNECT"), ("nffi", "no-port", "SITAWARE_FORCE_CONNECT"),
                                              ("nffi,ffi", "127.0.0.1:9", "one of nffi and ffi")])
def test_force_tracks_need_an_address_and_one_kind_of_message(to, connect, reason):
    done = subprocess.run([sys.executable, "direct.py", "--from", "tak", "--to", to], cwd=ROOT, capture_output=True, text=True, timeout=30,
                          env={**os.environ, "TAK_TLS": "0", "PYTHONPATH": PYTHONPATH, "SITAWARE_FORCE_CONNECT": connect})
    assert done.returncode != 0 and reason in done.stderr and "Traceback" not in done.stderr, done.stderr


def test_what_tak_placed_is_kept_when_a_save_fails_and_not_for_ever(tmp_path, monkeypatch):
    from protocols.vendors.tak.cot import DRAWING_LIFE_S
    from translator.c2.tak import TakStream
    stream = TakStream(str(tmp_path / "state" / "placed.json"))
    marker = cot_event("MARK-1", "a-h-G-U-C", 54.3, 25.4, "TANK")
    year = (datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    assert stream.decode(re.sub(rb'stale="[^"]*"', 'stale="{}"'.format(year).encode(), marker))
    assert stream.placed["MARK-1"][1] - time.time() <= DRAWING_LIFE_S + 1          # its deletion can be missed while the bridge is off
    assert stream.changed

    def refuse(*_):
        raise PermissionError("in use")                                             # Windows, while another program reads the file
    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", refuse)
        stream.save()
    assert stream.changed                                                           # tried again at the next turn
    stream.save()
    assert not stream.changed and list(TakStream(stream.path).placed) == ["MARK-1"]


def placed_stream(tmp_path):
    from translator.c2.tak import TakStream
    return TakStream(str(tmp_path / "placed.json"))


def test_a_marker_that_moved_is_kept_where_it_is_now(tmp_path):
    stream = placed_stream(tmp_path)
    for lat in (54.0, 55.0):
        stream.decode(cot_event("M1", "a-h-G-U-C", lat, 25.0, "TANK"))
        assert stream.changed
        stream.save()
    assert 'lat="55.0"' in placed_stream(tmp_path).placed["M1"][0]


def test_an_object_is_a_user_or_a_marker_never_both(tmp_path):
    stream = placed_stream(tmp_path)
    stream.decode(cot_event("U1", "a-f-G-U-C", 54.0, 25.0, "ALPHA"))                # the first event of a client may lack its device and team
    stream.decode(tak_user("U1", "ALPHA"))
    assert "U1" in stream.users and "U1" not in stream.placed
    assert stream.decode(tak_delete("U1"))[0][0]["_delete"] and not stream.users and not stream.placed


def test_an_alarm_inside_a_position_does_not_replace_the_position(tmp_path):
    stream = placed_stream(tmp_path)
    stream.decode(tak_user("U1", "ALPHA"))
    moved = tak_user("U1", "ALPHA", '<emergency type="911 Alert">ALPHA</emergency>').replace(b'lat="54.2"', b'lat="55.5"')
    (record, _), = stream.decode(moved)
    assert record["lat_deg"] == 55.5 and record["emergency_str"] == "911 Alert"


def test_a_geofence_alarm_ends_by_itself_and_a_call_for_help_does_not(tmp_path):
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime('stale="%Y-%m-%dT%H:%M:%S.000Z"').encode()
    old = lambda alarm: re.sub(rb'stale="[^"]*"', past, alarm)   # noqa: E731
    stream = placed_stream(tmp_path)
    stream.decode(old(tak_alarm("U1").replace(b"b-a-o-tbl", b"b-a-g")))
    assert "emergency_str" not in stream.decode(tak_user("U1", "ALPHA"))[0][0]       # nobody cancels a geofence alarm
    stream.decode(old(tak_alarm("U1")))
    assert stream.decode(tak_user("U1", "ALPHA"))[0][0]["emergency_str"] == "911 Alert"     # until the user cancels it


@pytest.mark.parametrize("address", ["sitaware..example.org:7000", "192.0.2.1:70000", "192.0.2.1:0", "x" * 70 + ".example.org:7000"])
def test_an_address_that_cannot_exist_is_refused_at_the_start(monkeypatch, address):
    import direct
    monkeypatch.setenv("SITAWARE_FORCE_CONNECT", address)
    with pytest.raises(SystemExit, match="host:port"):
        direct._addresses("SITAWARE_FORCE_CONNECT")
