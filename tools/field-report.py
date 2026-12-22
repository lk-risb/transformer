#!/usr/bin/env python3
"""What each protocol's decoder produces (from transformer/tests/vectors) and which of those keys the SAPIENT view does not carry.

Run with the dev venv: `compose/zenoh-admin/.venv/bin/python tools/field-report.py`. Read-only; prints text. The JSON view carries every key, so a key listed
under "not in SAPIENT" is still in the fabric: it only does not survive a hop that goes through SAPIENT. The report is only as wide as the vectors are,
so a protocol with no vector shows up as "no vectors" instead of being left out.
"""
import json
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("transformer", "transformer/control", "transformer/protocols/vendors/random", "transformer/generated", "compose/generated"):
    sys.path.insert(0, os.path.join(ROOT, sub))

from translator import engine, fabric  # noqa: E402,F401
from protocols.vendors.sapient.flex335 import _SAPIENT_CARRIED  # noqa: E402

VECTORS = os.path.join(ROOT, "transformer", "tests", "vectors")
seen = {}
for route in sorted(d for d in os.listdir(VECTORS) if os.path.isdir(os.path.join(VECTORS, d))):
    folder = os.path.join(VECTORS, route)
    keys = set()
    decoder = engine.new_decoder(engine.load_routes()[route])
    for name in sorted(os.listdir(folder)):
        vector = json.load(open(os.path.join(folder, name), encoding="utf-8"))
        data = bytes.fromhex(vector["input_hex"]) if "input_hex" in vector else vector["input"].encode()
        for record, _hints in decoder.decode(data, vector.get("origin", "vector")):
            keys |= {k for k in record if not k.startswith("_")}
    seen[route] = keys

for route, keys in seen.items():
    lost = sorted(k for k in keys if k not in _SAPIENT_CARRIED)
    print("{:<14} {:>3} keys; not in SAPIENT: {}".format(route, len(keys), ", ".join(lost) or "none"))
print()
print("no vectors yet: " + ", ".join(sorted(set(engine.load_routes()) - set(seen))))
