<div align="center">

# transformer

**Data translation engine on Zenoh: one pure module per protocol turns sensor and C2 formats into normalized tracks and back.**

[![Zenoh](https://img.shields.io/badge/Zenoh-1.9.0-blue)](https://zenoh.io/)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![ATAK](https://img.shields.io/badge/ATAK-CoT-4c9a4c)](https://tak.gov/)
[![SitaWare](https://img.shields.io/badge/SitaWare-NVG%202.0-6c5ce7)](https://systematic.com/)
[![ASTERIX](https://img.shields.io/badge/ASTERIX-39%20categories-0a7ea4)](https://www.eurocontrol.int/asterix)
[![SAPIENT](https://img.shields.io/badge/SAPIENT-BSI%20Flex%20335-8a2be2)](https://www.gov.uk/government/publications/sapient-autonomy-and-sensor-integration)
[![Secrets](https://img.shields.io/badge/secrets-gitleaks-blue)](SECURITY.md)
[![License](https://img.shields.io/badge/License-EUPL--1.2-blue)](LICENSE)

</div>

A route (a `.route.json` file) says which source to read, which protocol module decodes it, which checks run and where the result goes.
Lietuviškai: [README-LT.md](README-LT.md).

**Protocols:** ASTERIX (39 categories: all with a public specification), SAPIENT BSI Flex 335 v2, STANAG 4586 / 4607 / 4609 / 5516, NFFI, FFI, TAK CoT (XML and JSON), NVG 2.0, CAP, GeoJSON, JSON,
MQTT JSON, AARTOS, mission routes, sensor health, camera sites.

What each protocol was written from, and how far to trust it: [docs/references](docs/references/README.md).

## Install

Python 3.11 or newer.

```sh
git clone https://github.com/lk-risb/transformer.git
cd transformer
```

Linux and macOS:

```sh
python3 -m venv .venv
. .venv/bin/activate
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

Then, on every system:

```sh
pip install -r requirements.txt
python tools/generate_protobuf.py
```

The second command builds the protobuf bindings in `generated/`. Run it again after an update. To test: `pip install pytest`, then `python -m pytest -q`.

## Run without Zenoh

Straight from a sensor to TAK Server and SitaWare HQ:

```sh
python direct.py cat48@udp_listen generic_json@udp_listen:5500 --to tak,sitaware
```

- `ROUTE@SOURCE` is a socket the route names (`cat48@udp_listen`), or `tcp_listen:PORT` / `udp_listen:PORT` for any route.
- `--from tak,sitaware` reads from them too. Nothing goes back to the system it came from.
- `--to nffi` (or `ffi`) sends TAK users to SitaWare as force tracks. The NVG feed never holds them.
- `--merge` gives one marker to one object: two radars on the same target, or a radar track and an aircraft with the same ICAO address or squawk.

Every setting is in [docs/running.md](docs/running.md). Tested against stand-ins only, not against a real TAK Server or SitaWare HQ.

## Run on Zenoh

```sh
python main.py cot cat48@zenoh
```

It connects to `ZENOH_LOCAL_ENDPOINT` (default `tcp/127.0.0.1:7448`) and publishes each track as JSON, SAPIENT and protobuf.

## Add a protocol

Add a folder under `protocols/vendors/`; the engine is not edited.

1. `<protocol>.py` with `decode(data, origin) -> [(record, hints)]` and, where it has one, `encode(...)`. Pure code: no sockets, keys, environment or files.
2. `<protocol>.route.json` beside it: `name`, `protocol`, `input`, `output`, and optional `sources`, `stages`, `transforms`, `message`.
3. One example in `tests/vectors/<route>/<case>.json`, and its origin in `tests/vectors/SOURCES.md`. A test fails without it.

## Folders

```text
engine.py, main.py    routes, sources, framing, publishing
direct.py, c2/        without Zenoh: TAK and SitaWare connections
protocols/            one folder per protocol
layers/               how a track looks in TAK (CoT) and SitaWare (NVG)
fusion/               the rules for one marker per object
checks.py             duplicate checks, radar and sensor privacy
tools/                field report, loss matrix, ASTERIX checks, fuzz.py (damaged messages to every decoder)
```

In Python the program is imported as `translator`.

## Releases

`tools/release.sh [major|minor|patch]` makes a signed version tag and pushes it. Run it on your own machine, on a clean `main`.
It first runs `tools/release-test.sh` (the checks of this repository). A failed or skipped check refuses the tag.
Set `NVG_XSD` to your copy of the NVG 2.0 schema and install `lxml`.
`--dry-run` checks and tags nothing. For the signing key (once), see the top of `tools/release.sh`.
