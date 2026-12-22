#!/usr/bin/env python3
"""Parse every ASTERIX vector in transformer/tests/vectors with the independent `asterix_decoder` package and list the data items it finds, so a frame the
standard's own item layout cannot read shows up. Needs `pip install asterix_decoder` (not a dependency of EFDI; run it in a scratch venv)."""
import glob
import json
import sys

import asterix

for path in sorted(glob.glob("transformer/tests/vectors/cat*/*.json")):
    data = bytes.fromhex(json.load(open(path))["input_hex"])
    try:
        records = asterix.parse(data)
    except Exception as exc:  # noqa: BLE001 - report and go on
        print(path, "ERROR", str(exc)[:80]); continue
    items = sorted(k for k in (records[0] if records else {}) if k.startswith("I"))
    print(path.replace("transformer/tests/vectors/", ""), "records:", len(records), "items:", ",".join(items) or "none")
