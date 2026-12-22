#!/usr/bin/env python3
"""Feed damaged messages to every decoder and draw what comes out: tools/fuzz.py [seconds for each protocol] [seed]

Starts from the messages in transformer/tests/vectors, changes a few bytes or JSON values and decodes the result. Prints every kind of exception with its place, how
often it came and one input that causes it. A decoder may refuse a message with ValueError; anything else, or a call of more than one second, is a fault and the
exit code is 1. The same seed gives the same inputs."""
import collections
import copy
import importlib
import json
import os
import random
import signal
import sys
import time
import traceback
import xml.etree.ElementTree as ET
import zlib
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for sub in ("transformer", "transformer/control", "transformer/generated", "compose/generated", "compose/generated/protocols", "compose"):
    sys.path.insert(0, os.path.join(ROOT, sub))

from translator import engine, fabric  # noqa: E402,F401
from layers.vendors.sitaware import sitaware_layer  # noqa: E402
from layers.vendors.tak import tak_layer  # noqa: E402
from protocols.vendors.random import finite, identity  # noqa: E402
from protocols.vendors.sapient import flex335  # noqa: E402

VECTORS = os.path.join(ROOT, "transformer", "tests", "vectors")
ODD = [None, [], {}, [1], True, -1, 0, 1e999, float("nan"), 1e300, -91, 181, "", "x", "nan", "\x00", "\ud800", "9" * 400, "a" * 5000, {"a": {"b": []}}, "<x&\"'>", 2 ** 70]


class Slow(Exception):
    pass


def places(value, path=()):
    for key, inner in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield path + (key,)
        yield from places(inner, path + (key,))


def damaged_json(value, rnd) -> bytes:
    for _ in range(rnd.randint(1, 3)):
        found = list(places(value))
        if not found:
            break
        *path, last = rnd.choice(found)
        target = value
        for key in path:
            target = target[key]
        if rnd.random() < 0.15:
            del target[last]
        else:
            target[last] = copy.deepcopy(rnd.choice(ODD))
    return json.dumps(value).encode()


def damaged_bytes(data: bytes, rnd) -> bytes:
    out = bytearray(data)
    for _ in range(rnd.choice((1, 1, 2, 4, 8))):
        if not out:
            break
        at, other = rnd.randrange(len(out)), rnd.randrange(len(out))
        change = rnd.randrange(6)
        if change == 0:
            out[at] ^= 1 << rnd.randrange(8)
        elif change == 1:
            out[at] = rnd.choice((0, 255, 128, 127, rnd.randrange(256)))
        elif change == 2:
            del out[at:at + rnd.randint(1, 8)]
        elif change == 3:
            out[at:at] = rnd.randbytes(rnd.randint(1, 8))
        elif change == 4:
            del out[at:]
        else:
            out[at:at + 4] = out[other:other + 4]
    if len(out) > 3 and rnd.random() < 0.6:
        out[1:3] = len(out).to_bytes(2, "big")          # a correct ASTERIX length, or the decoder stops at the header
    return bytes(out)


def damage(data: bytes, rnd) -> bytes:
    if data[:1] in (b"{", b"[") and rnd.random() < 0.7:
        return damaged_json(json.loads(data), rnd)
    return damaged_bytes(data, rnd)


def draw(record: dict) -> None:
    for event in tak_layer.shape_cots(record, tak_layer.cot_type_for(record, "a-u-G", 60)[0], stale_s=60):
        ET.fromstring(event)
    sitaware_layer.track_to_nvg_item(record, "SUGP------*****")
    flex335.track_to_sapient(record)


def fuzz(job) -> tuple:
    name, seconds, seed = job
    rnd = random.Random(seed * 1000 + zlib.crc32(name.encode()))
    folder = os.path.join(VECTORS, name)
    vectors = []
    for file in sorted(os.listdir(folder)):
        with open(os.path.join(folder, file), encoding="utf-8") as handle:
            vectors.append(json.load(handle))
        os.environ.update(vectors[-1].get("env", {}))
    route = engine.load_routes()[name]
    protocol = importlib.import_module(route["protocol"])
    faults, inputs, records = collections.OrderedDict(), 0, 0

    def alarm(*_):
        raise Slow("more than one second")

    def guarded(stage, data, call):
        signal.setitimer(signal.ITIMER_REAL, 1.0)
        try:
            return call()
        except Exception as error:  # noqa: BLE001 - finding them is the point
            signal.setitimer(signal.ITIMER_REAL, 0)
            if stage != "decode" or type(error) is not ValueError:
                own = [f for f in traceback.extract_tb(error.__traceback__) if os.path.realpath(ROOT) in os.path.realpath(f.filename)][-1]
                place = (stage, type(error).__name__, os.path.basename(own.filename), own.lineno)
                faults.setdefault(place, [0, str(error)[:120], data[:200]])[0] += 1
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        return None

    signal.signal(signal.SIGALRM, alarm)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if inputs % 200 == 0:                           # some decoders remember earlier messages
            decoder = engine.new_decoder(route, protocol)
        inputs += 1
        vector = rnd.choice(vectors)
        data = damage(bytes.fromhex(vector["input_hex"]) if "input_hex" in vector else vector["input"].encode(), rnd)
        for record, _hints in guarded("decode", data, lambda: decoder.decode(data, vector.get("origin", "x"))) or ():
            record = dict(record)
            if guarded("engine", data, lambda: finite.usable(record) and (identity.normalize(record) or True)):
                records += 1
                guarded("draw", data, lambda: draw(record))
    return name, inputs, records, faults


def quiet() -> None:
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")          # a decoder logs every message it refuses


def main() -> int:
    seconds, seed = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0, int(sys.argv[2]) if len(sys.argv) > 2 else 1
    names = sorted(entry.name for entry in os.scandir(VECTORS) if entry.is_dir())
    failed = False
    with Pool(initializer=quiet) as pool:
        for name, inputs, records, faults in pool.imap_unordered(fuzz, [(name, seconds, seed) for name in names]):
            print(f"{name:<16}{inputs:>9} inputs{records:>9} records{len(faults):>4} faults", flush=True)
            for (stage, kind, file, line), (count, words, data) in faults.items():
                failed = True
                print(f"  {stage}: {kind} at {file}:{line}, {count} times: {words}\n    {data!r}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
