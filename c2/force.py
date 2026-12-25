"""Direct mode and SitaWare's force tracking: TAK users go out as NFFI or FFI messages (layers/vendors/sitaware/force_tracks.py), with no Zenoh.

SitaWare waits: an IP1 Client in its NFFI and FFI manager listens on a port, and this sink connects to it. A new connection gets every user at once,
then each report as it comes, and all of them again every `refresh_s`. A user who stands still is sent when something other than the time changes, and
otherwise every `keepalive_s` only (0 = like a moving one). There is no delete in these messages: a user who is silent for `stale_s`, or
whose client left TAK, is no longer sent, and SitaWare ages the symbol itself. The link has no login and no encryption: it belongs on a VPN.
"""

from __future__ import annotations

import select
import socket
import threading
import time

from layers.vendors.sitaware import force_tracks
from protocols.vendors.random import finite
from protocols.vendors.random.tak_transport import _enable_keepalive

BUILDERS = {"nffi": force_tracks.nffi, "ffi": force_tracks.ffi}


class ForceSink:
    """Records -> force tracks -> SitaWare's IP1 Client."""

    def __init__(self, name: str, sender: force_tracks.Sender, targets: list[tuple[str, int]], stale_s: float = 600.0, refresh_s: float = 30.0,
                 reconnect_s: float = 10.0, keepalive_s: float = 60.0) -> None:
        if not targets:
            raise SystemExit("SITAWARE_FORCE_CONNECT must name the host:port where SitaWare's IP1 Client waits")
        if sender.version not in ("1.3", "1.4") or sender.symbols not in ("APP-6(B)", "APP-6(D)"):
            raise SystemExit("SITAWARE_NFFI_VERSION is 1.3 or 1.4, SITAWARE_FFI_SYMBOLS is APP-6(B) or APP-6(D)")
        self.name, self.build, self.sender = name, BUILDERS[name], sender
        self.stale_s, self.refresh_s, self.reconnect_s = stale_s, refresh_s, reconnect_s
        self.keepalive_s = keepalive_s
        # uid -> (reported at, number of the send, message, what stands still or None, when that number was given)
        self.table: dict[str, tuple[float, int, bytes, bytes | None, float]] = {}
        self.reports, self.closed = 0, False
        self.changed = threading.Condition()
        for target in targets:
            threading.Thread(target=self._run, args=target, name="{}-{}".format(name, target[0]), daemon=True).start()

    def offer(self, topic: str, track: dict) -> None:
        uid = str(track.get("uid") or "")
        if track.get("_delete"):
            with self.changed:
                self.table.pop(uid, None)
            return
        message = self.build(track, self.sender) if "/friendly/" in topic else None
        if message is None:
            return
        still = None
        if self.keepalive_s and not finite.number(track.get("speed_ms")):          # no speed, or a speed of 0
            still = self.build(dict(track, cot_time_epoch_s=1.0, _ts=1.0), self.sender, 1.0)        # the message without its times
        with self.changed:
            now, old = time.monotonic(), self.table.get(uid)
            if old and still and old[3] == still:               # kept fresh for a new connection; sent when the keep-alive is due
                self.table[uid] = (now, old[1], message, still, old[4])
                return
            self.reports += 1
            self.table[uid] = (now, self.reports, message, still, now)
            self.changed.notify_all()

    def due(self, sent: int, again: bool = False) -> tuple[int, list[bytes]]:
        """(number of the newest send, the messages numbered after `sent`, and with `again` all that move); users silent for stale_s leave."""
        with self.changed:
            now = time.monotonic()
            self.table = {uid: row for uid, row in self.table.items() if row[0] >= now - self.stale_s}
            for uid, (seen, _, message, still, numbered) in list(self.table.items()):
                if still and now - numbered >= self.keepalive_s:            # a new number: every connection takes it
                    self.reports += 1
                    self.table[uid] = (seen, self.reports, message, still, now)
            return self.reports, [message for _, number, message, still, _ in self.table.values() if number > sent or (again and not still)]

    def _run(self, host: str, port: int) -> None:
        while not self.closed:
            try:
                with socket.create_connection((host, port), timeout=10) as sock:       # the time also ends a write to a client that does not read
                    _enable_keepalive(sock)
                    print("{} connected to {}:{}".format(self.name.upper(), host, port), flush=True)
                    self._feed(sock)
            except OSError as exc:
                if not self.closed:
                    print("{} {}:{}: {} - retry in {:.0f}s".format(self.name.upper(), host, port, exc, self.reconnect_s), flush=True)
                    time.sleep(self.reconnect_s)

    def _feed(self, sock: socket.socket) -> None:
        sent, refreshed = 0, time.monotonic()
        while not self.closed:
            if select.select([sock], [], [], 0)[0] and not sock.recv(65536):           # SitaWare says nothing here: a read is its goodbye
                raise ConnectionError("connection closed")
            again = time.monotonic() - refreshed >= self.refresh_s
            if again:
                refreshed = time.monotonic()
            sent, messages = self.due(sent, again)
            for message in messages:
                sock.sendall(message)
            with self.changed:
                if self.reports == sent:
                    self.changed.wait(min(1.0, self.refresh_s))

    def close(self) -> None:
        with self.changed:
            self.closed = True
            self.changed.notify_all()
