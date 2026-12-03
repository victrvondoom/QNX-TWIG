#!/bin/sh
# Deploy QNX-Twig to a QNX 8.0 target over ssh, run the evidence suite on the
# target, and copy the raw results back. Everything that is measured runs on
# QNX; the host only copies files and analyses them afterwards.
#
#   TARGET=root@192.168.122.10 ARCH=x86_64 scripts/target-run.sh
#   TWIG_AA_RUNS=30 TWIG_PRIO=60 TARGET=... scripts/target-run.sh   # any TWIG_* is forwarded
#
# Produces results/<arch>-<timestamp>/{twigbench.json,events.jsonl,uname.txt,...}
set -eu

: "${TARGET:?set TARGET=user@qnx-target}"
ARCH="${ARCH:-x86_64}"
SSH="${SSH:-ssh -o BatchMode=yes}"
SCP="${SCP:-scp -q -o BatchMode=yes}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$HERE/target/build/$ARCH"
OUT="$HERE/results/$ARCH-$(date +%Y%m%d-%H%M%S)"
RDIR=/tmp/twig

for b in twigd twigctl sensorfuse twigbench; do
    [ -x "$BIN/$b" ] || { echo "missing $BIN/$b — run: make -C target ARCH=$ARCH" >&2; exit 1; }
done
mkdir -p "$OUT"

$SSH "$TARGET" "rm -rf $RDIR && mkdir -p $RDIR"
$SCP "$BIN/twigd" "$BIN/twigctl" "$BIN/sensorfuse" "$BIN/twigbench" \
     "$HERE/scripts/on-target.sh" "$TARGET:$RDIR/"
ENVS=$(env | grep '^TWIG_[A-Z_]*=[A-Za-z0-9._-]*$' | tr '\n' ' ' || true)
$SSH "$TARGET" "env $ENVS sh $RDIR/on-target.sh $RDIR" | tee "$OUT/console.txt"
$SCP "$TARGET:$RDIR/out/*" "$OUT/"

# Provenance: exactly which sources produced these numbers.
{
    echo "git_commit=$(git -C "$HERE" rev-parse HEAD 2>/dev/null || echo unknown)"
    echo "git_dirty=$(git -C "$HERE" status --porcelain | wc -l | tr -d ' ')"
    echo "arch=$ARCH"
    echo "qcc=$(qcc -V 2>&1 | head -1 || true)"
    for b in twigd twigctl sensorfuse twigbench; do
        echo "sha256_$b=$(sha256sum "$BIN/$b" | cut -d' ' -f1)"
    done
} > "$OUT/provenance.txt"

(cd "$HERE/host" && python3 -m twig verify "$OUT/events.jsonl") | tee "$OUT/ledger.json"
python3 "$HERE/host/twig_analyze.py" "$OUT/events.jsonl" --markdown > "$OUT/report.md"
(cd "$HERE/host" && python3 -m twig report "$OUT/events.jsonl" -o "$OUT/report.html" >/dev/null)
echo "results: $OUT"
