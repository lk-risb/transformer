"""What does not move goes to TAK Server when what a user sees of it changes, and otherwise as a slow keep-alive.

One OnChange for one TAK Server connection. It compares the rendered CoT, so whatever never reaches the screen (a source's own `last_seen`)
costs nothing. Held back: an object with no speed that is a ground sensor or a drawn shape, or that has been the same for STILL_REPORTS
reports. Everything else is sent as it comes, and so is the first report of every object. A held object lives max(3 x keep-alive, its
source's `stale_s`) on the clients; when its source has said nothing for `stale_s`, `sweep` hands it to the caller to delete.
TAK_KEEPALIVE_S (default 60, at most 3600, 0 = send every report).
"""

import math
import os
import re
import threading
import time
from datetime import datetime, timedelta

from layers.vendors.tak.tak_layer import _speed_ms

KEEPALIVE_S = 60.0
STILL_REPORTS = 3
MAX_HELD = 50000      # beyond this an object is sent as it comes

_EVENT_TIMES = re.compile(r' (?:time|start|stale)="[^"]*"')
# The clock text track_to_cot writes into the remarks. A format not listed here only costs an extra send.
_CLOCK_TEXT = re.compile(r"(?:(?<=<remarks>)|(?<=\n))(?:TIME|RADAR CLOCK|ONLINE): [^\n<]*|(?<=DETECTION — )\d+s ago|(?<=last detection )\d+s ago")
_SENSOR_OR_SHAPE = re.compile(r'<event [^>]*type="(?:u-d-|a-[a-z]-G-E-S[-"])')


def _setting() -> float:
    try:
        wanted = float(os.environ.get("TAK_KEEPALIVE_S", "").strip() or KEEPALIVE_S)
    except ValueError:
        return KEEPALIVE_S
    return min(wanted, 3600.0) if math.isfinite(wanted) and wanted >= 0 else KEEPALIVE_S


def _with_lifetime(xml: str, seconds: float) -> str:
    start = datetime.fromisoformat(re.search(r' start="([^"]*)"', xml).group(1).replace("Z", "+00:00"))
    try:
        stale = (start + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    except OverflowError:
        return xml                                  # a report from the end of the calendar keeps its own lifetime
    return re.sub(r' stale="[^"]*"', ' stale="{}"'.format(stale), xml, count=1)


class OnChange:
    def __init__(self, sender) -> None:
        self.sender = sender
        self.keepalive_s = _setting()
        self.lock = threading.RLock()      # held from the decision to the queue, so a delete can not be queued behind an older marker
        self.held: dict[str, dict] = {}
        self.connects = 0

    def report(self, uid: str, track: dict, events: list, stale_s: float, render) -> None:
        """Send `events` (what `track` renders to now), unless the server already has them. `render()` draws them again later."""
        now = time.time()
        with self.lock:
            trail = track.get("shape_style") == "trail" or uid.endswith("-TRAIL")
            stamp = track.get("_ts")
            old = isinstance(stamp, (int, float)) and now - stamp >= stale_s      # a replayed report must not be given a new, long life
            gate = getattr(self.sender, "gate", None)
            if (not self.keepalive_s or trail or old or _speed_ms(track) != 0 or (gate is not None and not gate())
                    or (uid not in self.held and len(self.held) >= MAX_HELD)):
                self.held.pop(uid, None)
                self._send(events)
                return
            digest = hash(tuple(_CLOCK_TEXT.sub("", _EVENT_TIMES.sub("", xml)) for xml in events))
            entry = self.held.get(uid)
            same = entry is not None and entry["digest"] == digest
            count = entry["count"] + 1 if same else 1
            long_life = None
            # The first report of an object always goes as it is: something reported once lives its own stale time, in TAK as in SitaWare.
            if count >= STILL_REPORTS or (entry is not None and _SENSOR_OR_SHAPE.search(events[0])):
                long_life = max(3 * self.keepalive_s, stale_s)
            sent_at = entry["sent_at"] if same else None
            if not (same and entry["long"] and long_life and now - sent_at < self.keepalive_s):
                if not self._send([_with_lifetime(xml, long_life) for xml in events] if long_life else events):
                    self.held.pop(uid, None)
                    return
                sent_at = now
            self.held[uid] = {"digest": digest, "count": count, "long": bool(long_life), "sent_at": sent_at, "seen": now,
                              "stale_s": stale_s, "life": long_life or stale_s, "track": track, "render": render}

    def _send(self, events: list) -> bool:
        queued = True
        for xml in events:
            queued = self.sender.send(xml) is not False and queued
        return queued

    def forget(self, uid: str) -> None:
        with self.lock:
            self.held.pop(uid, None)

    def sweep(self, remove, allowed=None) -> None:
        """On the caller's clock: `remove(track)` for each held object whose source went silent, and everything again after a reconnect.
        One entry that fails is reported and passed over: the caller's thread also does its other clean-up."""
        now = time.time()
        with self.lock:
            for uid, entry in list(self.held.items()):
                if now - entry["seen"] < entry["stale_s"]:
                    continue
                del self.held[uid]
                if entry["long"]:          # also when the lifetime is its own stale time: clients ignore that for drawn shapes
                    try:
                        remove(entry["track"])
                    except Exception as exc:  # noqa: BLE001
                        print("TAK: {} not removed: {}".format(uid, exc), flush=True)
            connects = getattr(self.sender, "connects", 0)
            if connects == self.connects:
                return
            again, self.connects = self.connects > 0, connects
            if not again:
                return                                      # the first connection: what was queued for it is on its way
            for uid, entry in list(self.held.items()):
                try:
                    self._again(uid, entry, now, allowed)
                except Exception as exc:  # noqa: BLE001
                    print("TAK: {} not sent again: {}".format(uid, exc), flush=True)

    def _again(self, uid: str, entry: dict, now: float, allowed) -> None:
        if allowed is not None and not allowed(entry["track"]):
            del self.held[uid]
            return
        # shortcut: all at once; above the sender's queue (10000) the oldest are dropped and return only at their next keep-alive. Send in
        # batches when a feed holds that many standing objects.
        events = entry["render"]()                          # drawn now: a sensor's colour fades with time
        if events:
            self._send([_with_lifetime(xml, entry["life"]) for xml in events])
            entry["sent_at"] = now
