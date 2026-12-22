# Security Policy

## Supported Versions

`main` is the only supported branch.

## Reporting a Vulnerability

Please **do not** open a public issue for security vulnerabilities. Report privately to the repository owner so the report stays
confidential until a fix ships.

Include, where possible: the affected file, steps to reproduce (a payload that shows it is best), and the impact (what an attacker
could actually do).

You should receive an acknowledgement within a few days. There is no fixed SLA: this is a small project, but reports are taken
seriously and fixed by severity.

## Scope

The engine (`transformer/engine.py`, `checks.py`, `fabric.py`), the protocol modules under `transformer/protocols/` and their route
files. In scope: a payload that crashes or hangs a decoder, an XML document that expands or reads a file (the XML decoders use
`defusedxml`), a record that gets past a privacy transform (`radar_privacy`, `sensor_privacy`) with the fields it must remove, an echo
guard that can be bypassed, a committed credential.

## Secrets

No secrets are committed here, and the code needs none to run its tests. `.gitleaks.toml` and the `security` workflow scan the full
history on every push. A credential that reaches the history is rotated, not just deleted.
