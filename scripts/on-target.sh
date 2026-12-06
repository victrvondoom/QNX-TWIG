#!/bin/sh
# Runs ON the QNX 8.0 target (copied there by target-run.sh).
# Evidence suite:
#   1. twigbench           safe-point overhead, MsgSend RTT, on-target rollback
#   2. A/A experiments     gate=false vs gate=true while filter=ema (gate has no
#                          effect on EMA): measures the false-positive rate
#   3. A/B experiment      ema vs kalman: expected winner on tracking error
#   4. guardrail scenario  ema vs particle(50000): treatment overruns the
#                          deadline and must be rolled back on target
set -u
D="${1:-/tmp/twig}"
# Every parameter can be overridden from the environment (target-run.sh
# forwards TWIG_* variables), e.g. TWIG_AA_RUNS=30 TWIG_PRIO=60.
AA_RUNS="${TWIG_AA_RUNS:-10}"
PRIO="${TWIG_PRIO:-50}"
BUDGET_US="${TWIG_BUDGET_US:-1500}"
GUARD="${TWIG_GUARD:-3}"
DEFAULT_GUARD="${TWIG_DEFAULT_GUARD:-5}"
TICK_MS="${TWIG_TICK_MS:-10}"
AB_BLOCKS="${TWIG_AB_BLOCKS:-30}"
PF_PARTICLES="${TWIG_PF_PARTICLES:-50000}"
TRIALS="${TWIG_ROLLBACK_TRIALS:-50}"
cd "$D" || { echo "on-target.sh: cannot enter $D" >&2; exit 1; }
mkdir -p out
EV="$D/out/events.jsonl"
: > "$EV"
uname -a > out/uname.txt
pidin info > out/pidin-info.txt 2>/dev/null || true

./twigd -o "$EV" -g "$DEFAULT_GUARD" -t "$TICK_MS" &
TWIGD=$!
sleep 1

echo "== twigbench"
./twigbench -o out/twigbench.json -t "$TRIALS" -p "$PRIO" || echo "twigbench reported failures"
cat out/twigbench.json

./sensorfuse -p "$PRIO" -b "$BUDGET_US" > out/sensorfuse.log 2>&1 &
SF=$!
sleep 2
./twigctl clients

wait_done() {   # $1 = experiment id: wait until twigd wrote its exp_end (see demo.sh)
    i=0
    while [ $i -lt 600 ]; do
        s=$(./twigctl status)
        case "$s" in
            *'"state":"running"'*) ;;
            *) if grep -q "\"ev\":\"exp_end\",\"id\":\"$1\"" "$EV" 2>/dev/null; then
                   echo "$s"; return 0
               fi ;;
        esac
        sleep 1; i=$((i + 1))
    done
    echo "timeout waiting for $1 to end"; return 1
}

echo "== A/A calibration ($AA_RUNS experiments)"
./twigctl set filter ema
n=1
while [ $n -le "$AA_RUNS" ]; do
    ./twigctl start gate false true id=aa$n block_ms=400 blocks=20 washout=25 guard=$GUARD seed=$n
    wait_done "aa$n"
    n=$((n + 1))
done

echo "== A/B: ema vs kalman"
./twigctl start filter ema kalman id=ab-kalman block_ms=500 blocks=$AB_BLOCKS washout=50 guard=$GUARD seed=42
wait_done ab-kalman

echo "== Guardrail: ema vs particle($PF_PARTICLES)"
./twigctl set pf_particles "$PF_PARTICLES"
./twigctl start filter ema particle id=guard-pf block_ms=500 blocks=10 washout=25 guard=$GUARD seed=7
wait_done guard-pf
./twigctl flags

echo "== Admission control (must be rejected)"
./twigctl validate filter ema particle id=again blocks=3 block_ms=10 guard=0 || true

echo "== Live reconfiguration"
./twigctl config guard_misses 4
./twigctl config tick_ms 5
./twigctl set ema_alpha 300
./twigctl flags

echo "== Fail-safe: kill twigd, client must fall back to safe defaults"
./twigctl clear filter
./twigctl set filter kalman
sleep 1
kill $TWIGD
sleep 2
kill $SF 2>/dev/null
wait $SF 2>/dev/null
cat out/sensorfuse.log
echo "== done"
