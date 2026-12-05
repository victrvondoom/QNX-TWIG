#!/bin/sh
# The console in one command, with a real experiment waiting for your approval.
# One SIMULATED target (target/sim, Linux): not QNX. Prints the address and the
# sign-in tokens; Ctrl-C stops it. Options: --port N, --host ADDR, --no-ask.
cd "$(dirname "$0")/.." || exit 2
exec python3 scripts/console_demo.py "$@"
