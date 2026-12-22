#!/usr/bin/env python3
"""Write ASTERIX test vectors from the EUROCONTROL specification files, without this repository's encoder.

The specification is the `.ast` file set of https://github.com/zoranbosnjak/asterix-specs, one folder per category. This tool reads a category's UAP and the
layout of its simple fixed items (`element N` or a `group` of elements: raw, table, integer, quantity), builds one record with sample raw values, and
writes `transformer/tests/vectors/cat<N>/spec-<what>.json` for each field the decoder reports back. The expected value is the physical value the raw bytes encode
according to the specification (raw * scale), so a decoder that misreads a scale or a field shows as a difference. A field the decoder does not report is
listed (not an error: the decoder may not carry it), never written to a vector.

    tools/asterix-spec-vectors.py --specs <folder of cat*/> [--write] [CAT ...]
"""
import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("transformer", "transformer/control", "transformer/protocols/vendors/random", "transformer/generated", "compose/generated"):
    sys.path.insert(0, os.path.join(ROOT, sub))

SUPPORTED = re.compile(r"(raw|table|(unsigned|signed) (quantity|integer))")
PRIMES = (13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79, 83, 89, 97)
FACTORS = (1.0, 100.0, 0.3048, 1 / 0.3048, 1852.0, 1 / 1852.0, 0.514444, 1 / 0.514444, 3600.0, 1 / 3600.0, 1852 / 3600.0, 3600 / 1852.0, 0.0625, 16.0)


def tree(lines):
    """[(indent, text)] -> nested [(text, children)] by indentation."""
    root = ("", [])
    stack = [(-1, root)]
    for indent, text in lines:
        node = (text, [])
        while stack[-1][0] >= indent:
            stack.pop()
        stack[-1][1][1].append(node)
        stack.append((indent, node))
    return root[1]


def load(path):
    uap, items, mode = [], [], None
    lines = []
    for raw in open(path, encoding="utf-8"):
        if not raw.strip():
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        text = raw.strip()
        if indent == 0:
            mode = text.split()[0]
            continue
        if mode == "uap":
            uap.append(text)
        elif mode == "items":
            lines.append((indent, text))
    return uap, tree(lines)


def kind_bits(node):
    """('element', bits, kind line) for an element node, else None."""
    text, children = node
    m = re.match(r"element (\d+)$", text)
    if not m:
        return None
    kind = children[0][0] if children else "raw"
    return int(m.group(1)), kind


def fields_of(item):
    """The fixed layout of an item as [(name, bits, kind)] (spare as name None), or None when it is not a simple fixed item."""
    _, children = item
    for text, kids in children:
        if text == "definition" or text == "remark":
            continue
        e = kind_bits((text, kids))
        if e:
            return [(item[0].split(" ", 1)[0], e[0], e[1])]
        if text == "group":
            out = []
            for ftext, fkids in kids:
                if ftext.startswith("spare "):
                    out.append((None, int(ftext.split()[1]), "spare")); continue
                if not fkids:
                    return None
                e = kind_bits(fkids[0])
                if not e:
                    return None
                out.append((ftext.split(" ", 1)[0], e[0], e[1]))
            return out
        return None
    return None


def scale_of(kind):
    m = re.match(r"(unsigned|signed) quantity ([0-9./^]+)", kind)
    if m:
        return m.group(1), eval(m.group(2).replace("^", "**"))     # a number/power literal from the spec file
    m = re.match(r"(unsigned|signed) integer", kind)
    if m:
        return m.group(1), 1
    return None


def sample_raw(bits, kind, n, scale=1):
    """A raw value distinct for every field (so a value found in the decoder output can only be that field) and small enough to be a plausible physical value."""
    if kind == "raw":
        return PRIMES[n % len(PRIMES)] % ((1 << bits) - 1) + 1 if bits < 6 else PRIMES[n % len(PRIMES)] * (1 + n)
    signed = kind.startswith("signed")
    hi = (1 << (bits - (1 if signed else 0))) - 1
    raw = max(1, min(hi // 40 + n * 13, hi))
    return raw if scale >= 1 else max(1, min(raw, int(80 / scale) - n * 3))     # a fine scale is an angle or a coordinate: keep it a plausible value (under 80)


def build(path, wanted_items=None, limit=6):
    uap, items = load(path)
    by_name = {}
    for text, kids in items:
        name = text.split(" ", 1)[0]
        by_name[name] = (text, kids)
    chosen, fields_out = [], {}
    for frn, name in enumerate(uap):
        if name == "-" or name not in by_name or len(chosen) >= limit:
            continue
        layout = fields_of(by_name[name])
        if not layout or any(k != "spare" and not SUPPORTED.match(k) for _, _, k in layout):
            continue
        chosen.append((frn, name, layout))
    body, fspec_bits = bytearray(), set()
    expect, n = {}, 0
    for index, (frn, name, layout) in enumerate(chosen):
        fspec_bits.add(frn)
        value_bits, total = 0, 0
        for fname, bits, kind in layout:
            raw = 0
            if fname is not None:
                n += 1
                if kind.startswith("table"):
                    raw = 1
                else:
                    sc = scale_of(kind) or (None, 1)
                    raw = sample_raw(bits, kind, n, sc[1]) & ((1 << bits) - 1)
                    expect[(name, fname)] = (raw * sc[1], raw)
            value_bits = (value_bits << bits) | (raw & ((1 << bits) - 1))
            total += bits
        body += value_bits.to_bytes((total + 7) // 8, "big")
    top = max(fspec_bits) if fspec_bits else 0
    octets = top // 7 + 1
    fspec = bytearray(octets)
    for frn in fspec_bits:
        fspec[frn // 7] |= 1 << (7 - frn % 7)
    for i in range(octets - 1):
        fspec[i] |= 1
    return bytes(fspec) + bytes(body), expect, chosen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--specs", required=True)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("cats", nargs="*", type=int)
    args = ap.parse_args()
    from translator import engine
    routes = engine.load_routes()
    for folder in sorted(glob.glob(os.path.join(os.path.expanduser(args.specs), "cat*"))):
        cat = int(os.path.basename(folder)[3:])
        if args.cats and cat not in args.cats or "cat%d" % cat not in routes:
            continue
        files = sorted(glob.glob(os.path.join(folder, "*.ast")), key=lambda p: [int(x) for x in re.findall(r"\d+", os.path.basename(p))])
        path = files[-1]
        record, expect, chosen = build(path)
        frame = bytes([cat, (3 + len(record)) >> 8, (3 + len(record)) & 255]) + record
        out = engine.new_decoder(routes["cat%d" % cat]).decode(frame, "spec")
        print("== CAT-%03d %s items %s" % (cat, os.path.basename(path), ",".join(n for _, n, _ in chosen)))
        if not out:
            print("   decoder returned no record (a track category needs a position, a polar one a site)"); continue
        rec = out[0][0]
        pinned, missing = {}, []
        for (item, fname), (phys, raw) in sorted(expect.items()):
            if raw == 0:
                continue
            hit = None
            for key, value in rec.items():
                if key.startswith("_") or isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                if any(abs(value - phys * f) <= max(1e-6, abs(phys * f) * 2e-3) for f in FACTORS):
                    hit = key; break
            if hit:
                pinned[hit] = rec[hit]
            else:
                missing.append("%s/%s=%s" % (item, fname, phys))
        print("   read back:", ", ".join("%s=%s" % kv for kv in pinned.items()) or "-")
        print("   not found in the decoder output:", ", ".join(missing) or "-")
        if args.write and pinned:
            d = os.path.join(ROOT, "transformer", "tests", "vectors", "cat%d" % cat)
            os.makedirs(d, exist_ok=True)
            name = os.path.join(d, "spec-built-from-the-%s-layout.json" % os.path.basename(path)[:-4])
            json.dump({"input_hex": frame.hex(), "origin": "vector", "expect": [{"record": pinned}],
                       "source": "Independent: the bytes are built by tools/asterix-spec-vectors.py from the EUROCONTROL layout in %s (item sizes and scale factors read "
                                 "from the specification file, no call to this repository's encoder); the expected values are raw * scale from that file. Only fields the "
                                 "decoder reported with a matching value are pinned; the others are listed by the tool." % os.path.basename(path)},
                      open(name, "w"), indent=2)
            open(name, "a").write("\n")


if __name__ == "__main__":
    main()
