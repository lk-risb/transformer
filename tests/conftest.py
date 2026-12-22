"""Make the transformer importable and its protobuf bindings present, wherever this repository is checked out (alone, or as
the submodule transformer/ of another one). The bindings are not committed: a fresh checkout compiles them into
generated/ beside this folder on the first run."""
import importlib
import os
import pathlib
import subprocess
import sys
import tempfile

os.environ.setdefault("EFDI_STATS_DIR", os.path.join(tempfile.gettempdir(), "efdi-test-stats"))      # not the user's own state directory

HERE = pathlib.Path(__file__).resolve().parents[1]          # the root of this repository
for _sub in ("generated", "control", "."):
    if str(HERE / _sub) not in sys.path:
        sys.path.insert(0, str(HERE / _sub))


def _generate() -> None:
    subprocess.run([sys.executable, str(HERE / "tools" / "generate_protobuf.py")], check=True)


def pytest_configure(config):
    if not (HERE / "generated" / "protocols").exists():
        _generate()
        importlib.invalidate_caches()      # the folder was on the path before it existed
