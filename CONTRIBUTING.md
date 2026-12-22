# Contributing to transformer

## The hard rules

- **No secrets and no site values land here.** No real addresses, host names, tokens or names of people; examples use RFC 5737
  addresses and made-up names.
- **A protocol module is pure.** Bytes in, records out (`decode`), records in, bytes out (`encode`): no Zenoh, sockets, keys, roots,
  environment or state paths. All I/O is in `transformer/engine.py`.
- **A protocol is a folder, not an engine edit.** The module and its `<protocol>.route.json` go under `transformer/protocols/vendors/`;
  nothing in the engine is edited to add one.
- **Every route has a vector.** `transformer/tests/vectors/<route>/` holds at least one case, and `transformer/tests/vectors/SOURCES.md` says where its input
  came from. A protocol emits only what the source sends.
- **Never weaken a privacy transform or an echo guard** to make a feed appear; a test must cover any change to one.

## How we work

- **Branch + PR** against `main`; keep changes scoped and reviewable.
- **Keep it green.** `.venv/bin/pytest -q` passes before a change is handed over. Do not delete or loosen a test to get there.
- **Say what was tested.** Anything not run against a live Zenoh router or a real source says so.
