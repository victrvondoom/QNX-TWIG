#!/usr/bin/env bash
# Screenshot tour of the whole console: seeds a throw-away store exactly like
# scripts/ui-exchange-check.sh (the committed linux-sim demo evidence, a
# SIMULATION, not QNX, plus three SYNTHETIC received capsules), starts the
# console against one simulated target, then drives real flows in headless
# Chromium (ask, approve, run to the verdict, investigate, roll out, graph,
# metrics, cast and replay, Exchange, capsule, compare, palette, contrast,
# phone) and saves a screenshot of each to $SHOTS (default docs/screenshots).
# Needs node + playwright + chromium.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=${OUT:-$(mktemp -d)}; PORT=${PORT:-8798}; mkdir -p "$OUT"
export TWIG_HOME="$OUT" TWIG_DB="$OUT/twig.db"; unset TWIG_GITHUB_TOKEN
EV=docs/evidence/sim/demo-linux-sim/events.jsonl
(cd host && python3 - "$EV" > "$OUT/tokens.txt") <<'PY'
import sys
from twig.system import System
from twig import capsule as C
ev = "../" + sys.argv[1]
S = System()
print(S.identity.add_user("ana", ["approver"]))
print(S.identity.add_user("vic", ["viewer"]))
S.datasets.ingest("lab", ev, open(ev).read())
# SYNTHETIC test data: three received capsules built from the same linux-sim
# evidence. Two publishers declare a city (opt-in, shown as declared); one
# declares none, so the map must list it and not place it anywhere.
for exp, pub, loc in (("ab-kalman", "chennai-dev", {"label": "Chennai", "lat": 13.08, "lon": 80.27}),
                      ("ab-kalman", "anon-bench", None),
                      ("guard-pf", "berlin-lab", {"label": "Berlin", "lat": 52.52, "lon": 13.40})):
    c = C.build(ev, exp, publisher=pub, description="particle filter overran its budget", location=loc)["capsule"]
    S.exchange.import_text(C.dumps_pretty(c), user=None, source={"kind": "file", "name": f"from-{pub}.json"})
PY
if curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null; then echo "port $PORT is already serving; stop it or set PORT" >&2; exit 2; fi
# exec: $PID is the server itself, so the trap really stops it
(cd host && exec python3 -m twig serve --sim 1 --port "$PORT" > "$OUT/server.log" 2>&1) & PID=$!
trap 'kill $PID 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep 0.2; done
SHOTS=${SHOTS:-docs/screenshots}; mkdir -p "$SHOTS"
NODE_PATH=${NODE_PATH:-$(npm root -g)} node scripts/screenshots.js "$OUT" "http://127.0.0.1:$PORT/" "$SHOTS"
echo "screenshots: $SHOTS"
