#!/bin/sh
# One command for judges: runs every claim and writes results/judge/SCORECARD.md.
#   scripts/judge.sh                 everything that can run here (a few minutes)
#   scripts/judge.sh --no-browser    without the headless-browser check
#   scripts/judge.sh --no-tests      skip the host test suite (fastest look)
# On QNX:  source ~/qnx800/qnxsdp-env.sh && TARGET=root@<board-ip> scripts/judge.sh
cd "$(dirname "$0")/.." || exit 2
exec python3 scripts/judge.py "$@"
