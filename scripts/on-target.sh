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
cd "$D"
mkdir -p out
EV="$D/out/events.jsonl"
: > "$EV"
uname -a > out/uname.txt
pidin info > out/pidin-info.txt 2>/dev/null || true

./twigd -o "$EV" -g 5 &
TWIGD=$!
sleep 1

echo "== twigbench"
./twigbench -o out/twigbench.json -t 50 || echo "twigbench reported failures"
cat out/twigbench.json

./sensorfuse -p 50 -b 1500 > out/sensorfuse.log 2>&1 &
SF=$!
sleep 2
./twigctl clients

wait_done() {
    i=0
    while [ $i -lt 600 ]; do
        s=$(./twigctl status)
        case "$s" in *'"state":"running"'*) ;; *) sleep 1; echo "$s"; return 0;; esac
        sleep 1; i=$((i + 1))
    done
    echo "timeout"; return 1
}

echo "== A/A calibration (10 experiments)"
./twigctl set filter ema
n=1
while [ $n -le 10 ]; do
    ./twigctl start gate false true id=aa$n block_ms=400 blocks=20 washout=25 guard=3 seed=$n
    wait_done
    n=$((n + 1))
done

echo "== A/B: ema vs kalman"
./twigctl start filter ema kalman id=ab-kalman block_ms=500 blocks=30 washout=50 guard=3 seed=42
wait_done

echo "== Guardrail: ema vs particle(50000)"
./twigctl set pf_particles 50000
./twigctl start filter ema particle id=guard-pf block_ms=500 blocks=10 washout=25 guard=3 seed=7
wait_done
./twigctl flags

echo "== Admission control (must be rejected)"
./twigctl validate filter ema particle id=again blocks=3 block_ms=10 guard=0 || true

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
