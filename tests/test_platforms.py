"""The program starts the same way on Linux, macOS and Windows: no PYTHONPATH, no signal or file mode that only one of them has. CI runs all tests on all three."""
import os
import pathlib
import socket
import subprocess
import sys
import threading

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def first_lines(argv, tmp_path, wanted):
    """Start a program with nothing set up for it, from another folder; its output until `wanted` appears (or it ends)."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "TRANSLATOR_CHECKS_MODULE")}      # a host program names its own checks there
    env.update(PYTHONUNBUFFERED="1", POD_STATE_DIR=str(tmp_path), SITAWARE_HQ_NVG_PORT=str(free_port(socket.SOCK_STREAM)), SITAWARE_HQ_NVG_USER="u", SITAWARE_HQ_NVG_PASS="p" * 16)
    process = subprocess.Popen(argv, cwd=tmp_path, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    timer = threading.Timer(30, process.kill)
    timer.start()
    seen = ""
    try:
        for line in process.stdout:
            seen += line
            if wanted in line:
                break
    finally:
        timer.cancel()
        process.kill()
        process.wait()
    return seen


def test_direct_mode_starts_without_pythonpath(tmp_path):
    argv = [sys.executable, str(ROOT / "direct.py"), "sapient@tcp_listen:%d" % free_port(socket.SOCK_STREAM), "--to", "sitaware"]
    assert "direct mode running: 1 source" in first_lines(argv, tmp_path, "direct mode running")


def test_direct_mode_starts_where_there_is_no_sighup(tmp_path):
    code = "import signal, sys, runpy; vars(signal).pop('SIGHUP', None); sys.argv = sys.argv[1:]; sys.path.insert(0, sys.argv[0].removesuffix('direct.py')); runpy.run_path(sys.argv[0], run_name='__main__')"
    argv = [sys.executable, "-c", code, str(ROOT / "direct.py"), "generic_json@udp_listen:%d" % free_port(socket.SOCK_DGRAM), "--to", "sitaware"]
    assert "direct mode running: 1 source" in first_lines(argv, tmp_path, "direct mode running")


def test_the_export_address_is_read_where_files_have_no_owner_mode(tmp_path, monkeypatch, capsys):
    from translator.c2 import sitaware
    path = tmp_path / "url"
    path.write_text("https://sw.example.org/x\n")
    path.chmod(0o644)
    monkeypatch.setattr(sitaware, "FILE_MODES", False)
    assert sitaware.read_export_url(str(path)) == "https://sw.example.org/x"
    said = capsys.readouterr().out
    assert "only you can read" in said and "example.org" not in said


def test_time_zones_are_known_everywhere():
    """Windows has no time zone files of its own: requirements.txt brings them."""
    from zoneinfo import ZoneInfo
    assert str(ZoneInfo("Europe/Vilnius")) == "Europe/Vilnius"


def test_a_letter_the_output_cannot_show_does_not_stop_the_program():
    """Output that goes to a file on Windows knows only a few hundred letters. A name from a sensor, or an arrow of ours, must not end a connection."""
    code = "from translator import engine; engine.plain_output(); print('\\u2192 \\u017d\\u4e2d'); print('done')"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, cwd=ROOT, env=dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0"))
    assert done.returncode == 0 and b"done" in done.stdout, done.stderr


def test_both_programs_ask_for_that_output():
    assert "plain_output()" in (ROOT / "direct.py").read_text(encoding="utf-8")
    assert "plain_output()" in (ROOT / "engine.py").read_text(encoding="utf-8").split("def run(")[1]


def test_times_are_converted_without_the_system():
    """datetime.fromtimestamp asks the operating system, and Windows refuses a time before 1970."""
    from protocols.vendors.random import finite
    assert finite.utc(-1).isoformat() == "1969-12-31T23:59:59+00:00"
    assert finite.utc(1_800_000_000.25).isoformat() == "2027-01-15T08:00:00.250000+00:00"
    for bad in (float("nan"), float("inf"), 1e300, -1e300):
        with pytest.raises(ValueError):
            finite.utc(bad)
    users = [str(p.relative_to(ROOT)) for top in ("protocols", "layers", "c2", "fusion") for p in (ROOT / top).rglob("*.py")
             if "fromtimestamp(" in p.read_text(encoding="utf-8")]
    assert users == []


def test_the_feed_starts_without_asking_dns_for_this_machines_name(monkeypatch):
    """On a Mac that question can take half a minute (the GitHub runners do), and so it can wherever DNS does not answer."""
    from c2.sitaware import NvgFeedServer
    monkeypatch.setattr(socket, "getfqdn", lambda *a: pytest.fail("asked DNS"))
    NvgFeedServer(("127.0.0.1", 0), None, "/nvg", "u", "p", False, False).server_close()
