#!/usr/bin/env python3
"""Source x output loss matrix, measured: which keys of what a protocol decodes reach each output.

For every protocol with vectors (transformer/tests/vectors) this decodes each vector, then for each OUTPUT (TAK CoT, SitaWare NVG, SAPIENT, GeoJSON, ASTERIX CAT-062)
changes one key of the record at a time and checks whether that output changes. A key that changes nothing is not carried. Nothing is asserted from reading
the encoders: the number comes from running them. Run with the dev venv: `compose/zenoh-admin/.venv/bin/python tools/loss-matrix.py [--detail]`.

Read it as a lower bound on what is carried: a key that only matters for some values (an affiliation word the encoder does not know, a heading outside its
range) is tried with several values, and one change in any of them counts as carried. The JSON view carries every key, so "not carried" is about the
output named, not about the fabric. Outputs are the pure functions that exist; a protocol with no encoder (most decoders here) is not an output.
"""
import contextlib
import importlib
import io
import json
import math
import os
import sys
import time
import uuid

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("transformer", "transformer/control", "transformer/protocols/vendors/random", "transformer/generated", "compose/generated",
            "transformer/layers/vendors/tak", "transformer/layers/vendors/sitaware"):
    sys.path.insert(0, os.path.join(ROOT, sub))

time.time = lambda: 1_800_000_000.0                     # outputs that stamp "now" or draw a random id must be comparable run to run
uuid.uuid4 = lambda: uuid.UUID(int=1)

from translator import engine, fabric  # noqa: E402,F401
from protocols.vendors.asterix import cat  # noqa: E402
from protocols.vendors.random import geojson  # noqa: E402
from protocols.vendors.sapient import flex335  # noqa: E402
import tak_layer  # noqa: E402
import sitaware_layer  # noqa: E402


def _bytes(value):
    return value if isinstance(value, (bytes, str)) else value.SerializeToString()


OUTPUTS = {
    "cot": lambda t: tak_layer.track_to_cot(t, "a-f-G-U-C"),
    "nvg": lambda t: (lambda r: r[1] if r else None)(sitaware_layer.track_to_nvg_item(t, "SFGPUCI---")),
    "sapient": lambda t: (lambda m: _bytes(m) if m is not None else None)(flex335.track_to_sapient(t)),
    "geojson": lambda t: json.dumps(geojson.to_feature(t), sort_keys=True),
    "cat062": lambda t: cat.encode_cat062_record(t),
}


def _variants(value):
    if isinstance(value, bool):
        return [not value]
    if isinstance(value, (int, float)):
        return [value + 1.7, value * 2 + 1, -value - 3]
    if isinstance(value, str):
        return [value + "x", "hostile", "friendly", "unknown", "1"]
    if isinstance(value, (list, tuple)):
        return [list(value) + ["x"], []]
    if isinstance(value, dict):
        return [dict(value, _x="x")]
    return []


def measure(record: dict, output) -> tuple:
    """(carried keys, not-carried keys, stable) for one record and one output."""
    try:
        base, again = output(record), output(record)
    except Exception:
        return set(), set(), None
    if base is None or base != again:
        return set(), set(), None if base is None else False
    carried, lost = set(), set()
    for key, value in record.items():
        if key.startswith("_") or isinstance(value, bytes):
            continue
        changed = False
        for alt in _variants(value):
            if isinstance(alt, float) and not math.isfinite(alt):
                continue
            try:
                if output(dict(record, **{key: alt})) != base:
                    changed = True
                    break
            except Exception:
                changed = True              # the encoder noticed the key (it refused the odd value): it reads it
                break
        (carried if changed else lost).add(key)
    return carried, lost, True


def main(detail: bool) -> None:
    routes = engine.load_routes()
    vectors = os.path.join(ROOT, "transformer", "tests", "vectors")
    names = sorted(OUTPUTS)
    print("{:<14}".format("source") + "".join("{:>14}".format(n) for n in names))
    notes = []
    for route in sorted(d for d in os.listdir(vectors) if os.path.isdir(os.path.join(vectors, d))):
        decoder = engine.new_decoder(routes[route])
        carried = {n: set() for n in names}
        lost = {n: set() for n in names}
        state = {n: None for n in names}
        keys = set()
        for name in sorted(os.listdir(os.path.join(vectors, route))):
            vector = json.load(open(os.path.join(vectors, route, name), encoding="utf-8"))
            data = bytes.fromhex(vector["input_hex"]) if "input_hex" in vector else vector["input"].encode()
            for record, _hints in decoder.decode(data, vector.get("origin", "vector")):
                keys |= {k for k in record if not k.startswith("_") and not isinstance(record[k], bytes)}
                for out in names:
                    with contextlib.redirect_stdout(io.StringIO()):          # dropped_fields.note prints while an encoder runs
                        c, l, ok = measure(record, OUTPUTS[out])
                    if ok is not None:
                        state[out] = ok
                    carried[out] |= c
                    lost[out] |= l
        cells = []
        for out in names:
            if state[out] is None:
                cells.append("no output")          # the encoder gave nothing for these records (no position, refused)
            elif state[out] is False:
                cells.append("unstable")           # the output differs between two identical calls: nothing can be measured
            else:
                cells.append("{}/{}".format(len(carried[out]), len(keys)))
        print("{:<14}".format(route) + "".join("{:>14}".format(c) for c in cells))
        if detail:
            for out in names:
                if state[out] is not None:
                    notes.append("  {} -> {}: not carried: {}".format(route, out, ", ".join(sorted(lost[out] - carried[out])) or "none"))
    if detail:
        print("\n" + "\n".join(notes))
    else:
        print("\ncarried/decoded keys (a key counts as carried when changing it changes the output); --detail names the keys that are not")


if __name__ == "__main__":
    main("--detail" in sys.argv)
