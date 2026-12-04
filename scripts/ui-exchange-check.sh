#!/usr/bin/env bash
# Browser check of the TWIG Exchange console: seeds a throw-away store with the
# committed linux-sim demo evidence (a SIMULATION, not QNX), starts the console
# against one simulated target, and drives it in headless Chromium with
# Playwright. Screenshots land in $OUT. Needs node + playwright + chromium.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=${OUT:-$(mktemp -d)}; PORT=${PORT:-8799}; mkdir -p "$OUT"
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
c = C.build(ev, "guard-pf", publisher="berlin-lab", description="particle filter overran its budget")["capsule"]
S.exchange.import_text(C.dumps_pretty(c), user=None, source={"kind": "file", "name": "from-berlin.json"})
PY
if curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null; then echo "port $PORT is already serving; stop it or set PORT" >&2; exit 2; fi
# exec: $PID is the server itself, so the trap really stops it
(cd host && exec python3 -m twig serve --sim 1 --port "$PORT" > "$OUT/server.log" 2>&1) & PID=$!
trap 'kill $PID 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep 0.2; done
NODE_PATH=${NODE_PATH:-$(npm root -g)} node scripts/ui-exchange-check.js "$OUT" "http://127.0.0.1:$PORT/"
echo "screenshots: $OUT"
