#!/usr/bin/env bash
# Run each suite in isolation. No model files, network services, or desktop required.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
# Keep Unix socket paths short even when invoked from a deep pytest workspace.
home=$(mktemp -d /tmp/dgx-orb.XXXXXXXX)
trap 'rm -rf -- "$home"' EXIT
export HOME="$home" TMPDIR="$home"
for test in tests/test_*.py tests/{turns,busy}.py; do
  echo "$test"
  /usr/bin/python3 -IB "$test"
done
for scenario in one_francis fluid direction_live; do
  /usr/bin/python3 -IB "tests/$scenario.py" --dry-run
done
/usr/bin/python3 -IB tests/direction_live.py --dry-run --blank
