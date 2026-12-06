#!/bin/sh
# The TWIG CI gate as one step: what action.yml runs, and what you can run by hand.
#
#   scripts/ci-gate.sh
#       builds the target code for linux-sim, runs the guarded demo (scripts/evidence.sh),
#       then gates the evidence package it wrote. SIMULATION, labelled as such.
#   TWIG_GATE_DIR=docs/evidence/qnx/demo-qnx-x86_64-qemu TWIG_GATE_REQUIRE=qnx scripts/ci-gate.sh
#       gates an evidence package or TwigBench results directory that already exists.
#   TWIG_GATE_RUN=qnx TARGET=root@<ip> ARCH=x86_64 scripts/ci-gate.sh
#       builds with qcc and runs the demo on a QNX target over ssh. Needs the licensed
#       QNX SDP 8.0 (qcc on PATH: source ~/qnx800/qnxsdp-env.sh) and an ssh key for the
#       target, so only on your own runner. Not exercised by this repository's CI.
#
# Environment:
#   TWIG_GATE_RUN      none | linux-sim | qnx   (default: none if TWIG_GATE_DIR is set, else linux-sim)
#   TWIG_GATE_DIR      the directory to gate (when TWIG_GATE_RUN=none)
#   TWIG_GATE_REQUIRE  qnx | linux-sim | any    (default any)
#   TWIG_GATE_POLICY   policy JSON (optional; docs/CI_GATE.md)
#   TWIG_GATE_OUT      where gate.sarif, gate.junit.xml, gate.json and gate.md go (default results/gate)
# When $GITHUB_OUTPUT / $GITHUB_STEP_SUMMARY are set (GitHub Actions), it writes step
# outputs (exit-code, result, evidence-dir, sarif, junit, json, markdown) and the summary.
#
# Exit status: the gate's own (0 pass, 1 policy violation, 2 evidence invalid, tampered or
# unreadable); 2 as well when the run that should produce the evidence failed.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
RUN="${TWIG_GATE_RUN:-}"
DIR="${TWIG_GATE_DIR:-}"
[ -n "$RUN" ] || { [ -n "$DIR" ] && RUN=none || RUN=linux-sim; }
REQUIRE="${TWIG_GATE_REQUIRE:-any}"
OUT="${TWIG_GATE_OUT:-results/gate}"
mkdir -p "$OUT"

out() { [ -n "${GITHUB_OUTPUT:-}" ] && echo "$1=$2" >> "$GITHUB_OUTPUT"; return 0; }

case "$RUN" in
    none)
        [ -n "$DIR" ] || { echo "ci-gate: TWIG_GATE_RUN=none needs TWIG_GATE_DIR" >&2; exit 2; } ;;
    linux-sim|qnx)
        [ -z "$DIR" ] || { echo "ci-gate: TWIG_GATE_DIR is set and TWIG_GATE_RUN=$RUN: choose one" >&2; exit 2; }
        if [ "$RUN" = qnx ] && [ -z "${TARGET:-}" ]; then
            echo "ci-gate: TWIG_GATE_RUN=qnx needs TARGET=user@<qnx-ip> (and qcc on PATH)" >&2; exit 2
        fi
        [ "$RUN" = linux-sim ] && unset TARGET
        LOG="$OUT/evidence.log"
        echo "== guarded experiment: scripts/evidence.sh ($RUN)"
        sh "$HERE/scripts/evidence.sh" > "$LOG" 2>&1
        rc=$?
        DIR="$(sed -n 's/^platform: [^ ]*  ->  //p' "$LOG" | head -1)"
        if [ "$rc" -ne 0 ] || [ -z "$DIR" ] || [ ! -d "$DIR" ]; then
            tail -30 "$LOG"
            echo "ci-gate: scripts/evidence.sh failed (exit $rc): no evidence to gate; log in $LOG" >&2
            out exit-code 2; out result INVALID
            exit 2
        fi
        case "$DIR" in "$PWD"/*) DIR="${DIR#"$PWD"/}" ;; esac      # relative paths in SARIF and the summary
        sed -n '/^== report/,$p' "$LOG"
        echo "   (full log: $LOG)" ;;
    *)
        echo "ci-gate: TWIG_GATE_RUN must be none, linux-sim or qnx (got '$RUN')" >&2; exit 2 ;;
esac

set -- "$DIR" --require-platform "$REQUIRE" --sarif "$OUT/gate.sarif" --junit "$OUT/gate.junit.xml" \
    --json "$OUT/gate.json" --markdown "$OUT/gate.md"
[ -n "${TWIG_GATE_POLICY:-}" ] && set -- "$@" --policy "$TWIG_GATE_POLICY"
echo "== gate: twig gate $*"
PYTHONPATH="$HERE/host${PYTHONPATH:+:$PYTHONPATH}" python3 -m twig gate "$@"
rc=$?
case $rc in 0) res=PASS ;; 1) res=FAIL ;; *) res=INVALID ;; esac
out exit-code "$rc"; out result "$res"; out evidence-dir "$DIR"
out sarif "$OUT/gate.sarif"; out junit "$OUT/gate.junit.xml"; out json "$OUT/gate.json"; out markdown "$OUT/gate.md"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ] && [ -f "$OUT/gate.md" ]; then
    cat "$OUT/gate.md" >> "$GITHUB_STEP_SUMMARY"
fi
exit "$rc"
