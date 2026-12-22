#!/usr/bin/env bash
# The checks of this repo for tools/release.sh (the same ones .github/workflows runs). A missing tool is a failure.
# PYTHON=<interpreter> overrides .venv / python3.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
root="$PWD"
py="${PYTHON:-}"
[ -n "$py" ] || { py=python3; [ -x .venv/bin/python ] && py=.venv/bin/python; }
py="$(command -v "$py")" || { echo "release-test: missing tool: ${PYTHON:-python3}" >&2; exit 1; }
[[ $py = /* ]] || py="$root/$py"
PATH="$(dirname "$py"):$PATH"      # ansible-playbook and friends live beside the interpreter

bad=""
for tool in git gitleaks; do command -v "$tool" >/dev/null || bad="$bad [missing tool: $tool]"; done
# shellcheck disable=SC2043  # one module here, more in other repos
for module in pytest; do "$py" -c "import $module" 2>/dev/null || bad="$bad [missing python module: $module]"; done
step() { local name="$1"; shift; echo "== $name"; "$@" || bad="$bad [$name]"; }
step "secret scan" gitleaks git . --config .gitleaks.toml --no-banner --redact=100 --log-level warn --exit-code 1
step "tests" "$py" -m pytest -q -rs --color=no -p no:cacheprovider

[ -z "$bad" ] || { echo "release-test: failed:$bad" >&2; exit 1; }
echo "release-test: all checks passed"
