#!/bin/sh
# One command for the evidence package.
#
# On QNX (the real thing):
#   source ~/qnx800/qnxsdp-env.sh
#   TARGET=root@<qemu-or-board-ip> ARCH=x86_64 scripts/evidence.sh
#
# Rehearsal on Linux (SIMULATION, labelled as such everywhere):
#   scripts/evidence.sh
#
# Produces results/evidence-<platform>-<stamp>/ with:
#   build.log        the compiler run (qcc on QNX)
#   uname.txt        the system the demo ran on
#   pidin-info.txt   QNX system information (QNX only)
#   twigbench.json   safe-point overhead, MsgSend round trip, on-target rollback
#   events.jsonl     twigd's hash-chained ledger of the whole demo
#   ledger.json      `twig verify` result, checked against the head twigd reported
#   report.md/.html  analysed experiments: verdicts, p-values, latency, rollback
#   provenance.txt   commit, dirty files, compiler, build command, binary SHA-256, run id
#   console.txt      everything the demo printed
set -eu
HERE="$(cd "$(dirname "$0")/.." && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
BINS="twigd twigctl sensorfuse twigbench"
if [ -n "${TARGET:-}" ]; then
    PLATFORM=qnx; ARCH="${ARCH:-x86_64}"; BIN="$HERE/target/build/$ARCH"
    BUILD="make -C target ARCH=$ARCH"
    command -v qcc >/dev/null 2>&1 || { echo "qcc not found: source ~/qnx800/qnxsdp-env.sh first" >&2; exit 1; }
else
    PLATFORM=linux-sim; ARCH="$(uname -m)"; BIN="$HERE/target/build/linux-sim"
    BUILD="make -C target PLATFORM=linux-sim"
fi
OUT="$HERE/results/evidence-$PLATFORM-$STAMP"
mkdir -p "$OUT"
echo "platform: $PLATFORM  ->  $OUT"

echo "== build: $BUILD"
(cd "$HERE" && $BUILD clean >/dev/null 2>&1 || true; cd "$HERE" && $BUILD) > "$OUT/build.log" 2>&1 \
    || { tail -30 "$OUT/build.log"; echo "build failed: see $OUT/build.log" >&2; exit 1; }

SSH="${SSH:-ssh -o BatchMode=yes}"; SCP="${SCP:-scp -q -o BatchMode=yes}"
if [ "$PLATFORM" = qnx ]; then
    RDIR=/tmp/twig-evidence
    $SSH "$TARGET" "rm -rf $RDIR && mkdir -p $RDIR/bin"
    for b in $BINS; do $SCP "$BIN/$b" "$TARGET:$RDIR/bin/"; done
    $SCP "$HERE/scripts/demo.sh" "$TARGET:$RDIR/"
    ENVS=$(env | grep '^TWIG_[A-Z_]*=[A-Za-z0-9._-]*$' | tr '\n' ' ' || true)
    $SSH "$TARGET" "env $ENVS sh $RDIR/demo.sh $RDIR/bin $RDIR/out" | tee "$OUT/console.txt"
    $SCP "$TARGET:$RDIR/out/*" "$OUT/"
else
    TWIG_NAME="ev$$" sh "$HERE/scripts/demo.sh" "$BIN" "$OUT" | tee "$OUT/console.txt"
fi

{
    echo "platform=$PLATFORM"
    [ "$PLATFORM" = linux-sim ] && echo "NOTE=SIMULATION: Linux emulation of QNX IPC (target/sim). Not QNX evidence."
    echo "run_id=$PLATFORM-$STAMP"
    echo "target=${TARGET:-local}"
    echo "arch=$ARCH"
    echo "git_commit=$(git -C "$HERE" rev-parse HEAD 2>/dev/null || echo unknown)"
    echo "git_dirty_files=$(git -C "$HERE" status --porcelain 2>/dev/null | grep -v '^?? results/' | wc -l | tr -d ' ')"
    echo "build_command=$BUILD"
    if [ "$PLATFORM" = qnx ]; then echo "compiler=qcc $(qcc -V 2>&1 | grep -m1 -E "gcc_nto$ARCH( |$)" | tr -s " \t" " " | sed "s/^ //")"; else echo "compiler=$(cc --version | head -1)"; fi
    for b in $BINS; do echo "sha256_$b=$(sha256sum "$BIN/$b" | cut -d' ' -f1)"; done
} > "$OUT/provenance.txt"

# Chain check, plus: the line twigd named in its final status reply ({seq, head})
# must be in the file with exactly that hash (twigd logs a few more lines after it).
(cd "$HERE/host" && python3 - "$OUT/events.jsonl" "$OUT/final_status.json" > "$OUT/ledger.json") <<'PY'
import json, sys
from twig import ledger
lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
r = ledger.verify(lines)
try:
    st = json.loads([l for l in open(sys.argv[2]).read().splitlines() if l.startswith("{")][-1])
    anc = st.get("ledger") or {}
except (OSError, IndexError, ValueError):
    anc = {}
if anc.get("head"):
    hit = any(json.loads(l).get("seq") == anc.get("seq") and json.loads(l).get("h") == anc["head"] for l in lines)
    r["anchor"], r["anchored"] = anc, hit
    r["ok"] = bool(r["ok"] and hit)
print(json.dumps(r, indent=2))
PY
python3 "$HERE/host/twig_analyze.py" "$OUT/events.jsonl" --markdown > "$OUT/report.md"
(cd "$HERE/host" && python3 -m twig report "$OUT/events.jsonl" -o "$OUT/report.html" >/dev/null)
echo
echo "== ledger";  cat "$OUT/ledger.json"
echo "== report";  cat "$OUT/report.md"
echo "evidence: $OUT"
