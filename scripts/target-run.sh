#!/bin/sh
# Deploy QNX-Twig to a QNX 8.0 target over ssh, run the evidence suite on the
# target, and copy the raw results back. Everything that is measured runs on
# QNX; the host only copies files and analyses them afterwards.
#
#   TARGET=root@192.168.122.10 ARCH=x86_64 scripts/target-run.sh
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
$SSH "$TARGET" "sh $RDIR/on-target.sh $RDIR" | tee "$OUT/console.txt"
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

python3 "$HERE/host/twig_analyze.py" "$OUT/events.jsonl" --markdown > "$OUT/report.md"
echo "results: $OUT"
