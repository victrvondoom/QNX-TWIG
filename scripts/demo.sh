#!/bin/sh
# The three-minute TWIG story, run ON the target (QNX 8.0, or the Linux
# simulation build for rehearsal). Copied and started by scripts/evidence.sh.
#
#   sh demo.sh BINDIR OUTDIR
#
# 1. a real-time application runs under twigd
# 2. a controlled experiment: EMA vs Kalman in paired switchback blocks
# 3. an unsafe treatment: a particle filter sized (on THIS machine) to need
#    about twice the cycle budget
# 4. twigd rolls it back on the target, aborts the experiment, latches it;
#    the script issues no command between the start and the rollback
# 5. the latched value is refused; the ledger is verified afterwards (host)
set -u
B="$1"; O="$2"
mkdir -p "$O"
PRIO="${TWIG_PRIO:-50}"; BUDGET_US="${TWIG_BUDGET_US:-1500}"; PERIOD_US="${TWIG_PERIOD_US:-2000}"
AB_BLOCKS="${TWIG_AB_BLOCKS:-20}"; OVER_PCT="${TWIG_OVER_PCT:-200}"
say() { printf '\n== %s\n' "$*"; }
wait_done() {   # read-only polling: STATUS is not a state change
    i=0
    while [ $i -lt 600 ]; do
        s=$("$B/twigctl" status)
        case "$s" in *'"state":"running"'*) ;; *) echo "$s"; return 0;; esac
        sleep 1; i=$((i + 1))
    done
    echo "timeout"; return 1
}

say "0. platform"
uname -a | tee "$O/uname.txt"
pidin info > "$O/pidin-info.txt" 2>/dev/null || echo "(pidin not available: not QNX)" > "$O/pidin-info.txt"

say "1. start twigd and the 500 Hz SCHED_FIFO sensor-fusion loop (budget ${BUDGET_US} us)"
"$B/twigd" -o "$O/events.jsonl" > "$O/twigd.log" 2>&1 &
TWIGD=$!
"$B/twigctl" wait 300
"$B/sensorfuse" -p "$PRIO" -P "$PERIOD_US" -b "$BUDGET_US" > "$O/sensorfuse.log" 2>&1 &
SF=$!
"$B/twigctl" wait 1000
"$B/twigctl" clients
"$B/twigctl" flags

if [ -x "$B/twigbench" ]; then
    say "   twigbench: safe-point overhead and MsgSend round trip"
    "$B/twigbench" -o "$O/twigbench.json" -p "$PRIO" > "$O/twigbench.log" 2>&1 || echo "twigbench reported failures"
fi

say "2. controlled experiment: ema vs kalman, $AB_BLOCKS paired switchback blocks"
"$B/twigctl" start filter ema kalman id=ab-kalman block_ms=500 blocks="$AB_BLOCKS" washout=50 guard=3 seed=42
wait_done

say "3. unsafe treatment: particle filter calibrated to ~${OVER_PCT}% of the budget on this machine"
PF=$("$B/sensorfuse" -b "$BUDGET_US" -H "$OVER_PCT" 2>> "$O/calibration.jsonl")
echo "pf_particles = $PF"
"$B/twigctl" set pf_particles "$PF"
"$B/twigctl" start filter ema particle id=guard-pf block_ms=500 blocks=10 washout=25 guard=3 seed=7

say "4. no further commands: the target's guardrail decides"
wait_done
"$B/twigctl" flags

say "5. the tripped treatment is latched: a new experiment with it is refused"
"$B/twigctl" validate filter ema particle id=again block_ms=500 blocks=10 || true

"$B/twigctl" status > "$O/final_status.json"
kill "$SF" 2>/dev/null; wait "$SF" 2>/dev/null
kill "$TWIGD" 2>/dev/null; wait "$TWIGD" 2>/dev/null
cat "$O/sensorfuse.log"
say "done: evidence in $O"
