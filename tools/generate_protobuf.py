#!/usr/bin/env python3
"""Build the protobuf bindings (they are not committed) into transformer/generated/, where protocols/__init__.py looks for them.

Run it with the project's Python: `.venv/bin/python tools/generate_protobuf.py`. tests/conftest.py calls it when the folder is missing.
Two include roots: transformer/ for the track schemas, and the vendored SAPIENT schema's own folder (its files import each other as
`sapient_msg/...`). Needs grpcio-tools: its generated code matches the installed protobuf runtime."""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "transformer"
OUTPUT = SOURCE / "generated"
VENDOR = SOURCE / "protocols" / "vendors" / "sapient"


def generate() -> int:
    """Compile every .proto under transformer/protocols; returns the number of files compiled."""
    own = sorted(str(p.relative_to(SOURCE)) for p in (SOURCE / "protocols").rglob("*.proto") if "sapient_msg" not in p.parts)
    vendored = sorted(str(p.relative_to(VENDOR)) for p in (VENDOR / "sapient_msg").rglob("*.proto"))
    OUTPUT.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "-m", "grpc_tools.protoc", "-I", str(SOURCE), "-I", str(VENDOR), "--python_out=" + str(OUTPUT)] + own + vendored,
                   check=True, cwd=SOURCE)
    return len(own) + len(vendored)


if __name__ == "__main__":
    print("Generated {} Python protobuf bindings in {}".format(generate(), OUTPUT))
