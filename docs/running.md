# Running the transformer

One pure module per protocol turns sensor and C2 formats into normalized tracks and back; `engine.py` does all the input and output (Zenoh keys, TCP, UDP).

```text
engine.py, main.py   routes (.route.json files beside each protocol), sources, framing, publishing; main.py [route ...] runs them
checks.py            the checks and transforms a route can name (duplicate checks, radar and sensor privacy)
fusion/              one marker per object: track_merge.py (the rules), correlate.py (positions)
fabric.py            what the engine needs from Zenoh; the checks come from TRANSLATOR_CHECKS_MODULE (default checks.py)
direct.py, c2/       direct mode: routes straight to TAK Server and SitaWare HQ, no Zenoh
translator.py        the import name: `from translator import engine` resolves to the repository root
control/             namespace_prefix.py, zenoh_auth.py (the topic root and the Zenoh credentials)
protocols/vendors/   <vendor>/<protocol>.py and its .route.json; random/proto/*.proto the track schemas
layers/vendors/      how a track looks in TAK (CoT) and SitaWare (NVG)
tests/               the program's tests; tests/vectors/<route>/<case>.json with SOURCES.md
generated/           protobuf bindings, built on the first test run, not committed
```

## Direct to TAK and SitaWare

`python direct.py ROUTE@SOURCE ... --to tak,sitaware,nffi [--from tak,sitaware] [--merge]` works with no Zenoh and no router. Example, radar
plots in and TAK out: `TAK_HOST=tak.example.org TAK_CA=ca.pem TAK_CERT=cert.pem TAK_KEY=key.pem python direct.py cat48@udp_listen:50048 --to tak`.
In Windows PowerShell set each one first: `$env:TAK_HOST = "tak.example.org"`

| Setting | Meaning | Default |
|---|---|---|
| `DIRECT_BIND`, `DIRECT_ALLOW_PEERS` | address a `ROUTE@tcp_listen:PORT` or `@udp_listen:PORT` source listens on, and who may send to it | `127.0.0.1`, this machine only |
| `TAK_HOST`, `TAK_HOST_FALLBACK`, `TAK_PORT` | TAK Server | `127.0.0.1`, none, `8089` |
| `TAK_TLS`, `TAK_CA`, `TAK_CERT`, `TAK_KEY`, `TAK_TLS_SERVER_NAME` | TLS to TAK Server, both ways; `TAK_CA` is required with TLS | on |
| `TAK_KEEPALIVE_S` | what does not move is sent on change, and otherwise every this many seconds (`0` = send every report); see below | `60` |
| `TAK_INGEST_*` | other values for reading from TAK (`HOST`, `PORT`, `TLS`, `CA`, `CERT`, `KEY`) | the ones above |
| `SITAWARE_HQ_NVG_BIND`, `_PORT`, `_PATH` | the NVG feed SitaWare pulls | `127.0.0.1`, `8088`, `/nvg` |
| `SITAWARE_HQ_NVG_USER`, `_PASS`, `_TLS_CERT`, `_TLS_KEY` | login and certificate of that feed | none: refused unless you allow it by name |
| `SITAWARE_NVG_EXPORT_URL_FILE`, `SITAWARE_NVG_CA_FILE` | SitaWare's NVG export for `--from sitaware`: the file holding its address (the address is a password: `chmod 600`, or on Windows access for you alone) | none |
| `SITAWARE_FORCE_CONNECT` | for `--to nffi` or `--to ffi`: the `host:port` where SitaWare's IP1 Client waits | none |
| `SITAWARE_FORCE_SYSTEM`, `SITAWARE_FORCE_COUNTRY` | the source system and the three-letter country in each force track | `TAK`, `XXX` |
| `SITAWARE_FORCE_KEEPALIVE_S` | a user that stands still is sent on change, and otherwise every this many seconds (`0` = like a moving one) | `60` |
| `SITAWARE_NFFI_VERSION`, `SITAWARE_FFI_SYMBOLS` | `1.3` or `1.4`; `APP-6(B)` or `APP-6(D)` | `1.3`, `APP-6(B)` |
| `POD_STATE_DIR` | where radar positions, counters and the markers and drawings of TAK are kept | `~/.local/state/efdi-transformer` |

### What does not move

A ground sensor, a radar site or a drawn shape (from its second unchanged report), and any track with no speed (from its third), is held back: TAK Server gets it
again at once when something a user sees changes (not the clock text of its remarks), after a reconnect, and as a keep-alive every `TAK_KEEPALIVE_S`. It lives three
keep-alive periods on the clients, or its own stale time if that is longer. When its source is silent for that stale time, it is deleted. A TAK client
that connects later gets it at the next keep-alive. If the program stops, the object stays until its lifetime ends. Moving tracks and radar beams
are sent as before.

### TAK Server and SitaWare together

`python direct.py --from tak,sitaware --to tak,sitaware,nffi` joins the two:

| In TAK | In SitaWare |
|---|---|
| a friendly user (a device with a position) | a force track, over NFFI or FFI; a user of another side is not sent |
| a marker or a drawing | an object of the NVG feed, until a TAK user deletes it, it is stale, or a day has passed |
| a marker or a drawing | an object of an exported SitaWare layer, until it is removed there |

In SitaWare: add an NVG Import Subscription with the address of the feed, add an IP1 Client in the NFFI and FFI manager (its port is the one in
`SITAWARE_FORCE_CONNECT`), and make an NVG export of the layers TAK users must see. Do not export the layer that shows the force tracks: each TAK user would come
back to TAK as a second marker. NFFI and FFI have no login and no encryption: use a VPN.

A source that fails (port in use, crash) stops the program or is named at start: run it under systemd or another supervisor.

## Drones (STANAG 4609)

The route `stanag4609` reads the telemetry (MISB ST 0601) of a drone's video stream: one packet for each message, or an MPEG transport stream. The video itself is not decoded.

| Setting | Meaning | Default |
|---|---|---|
| `STANAG4609_PORT`, `STANAG4609_BIND`, `STANAG4609_ALLOW` | listen on UDP; the address to listen on; who may send, as `name=address` | off, `127.0.0.1`, this machine only |
| `STANAG4609_MAX_HZ` | positions a second for each drone (`0` = every packet) | `2` |

Example: `STANAG4609_PORT=46090 python direct.py stanag4609@udp_listen --to tak`. A drone is named after its Zenoh key or its sender's name in the allow list, else after its own tail number or call sign.

## Run and test

`python main.py generic_json` runs a route from any folder (a route name, optionally
`route@source`, for example `cat48@udp_listen`). Tests: `python3 -m pytest` (needs pytest, protobuf, grpcio-tools;
eclipse-zenoh for the Zenoh round trip). A deployment with checks of its own names their module in `TRANSLATOR_CHECKS_MODULE` instead of changing a file here.
