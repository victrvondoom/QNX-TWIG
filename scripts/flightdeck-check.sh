#!/usr/bin/env bash
# Browser check of the TWIG Flight Deck (headless Chromium + Playwright). Real server, real replay documents.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=${OUT:-$(mktemp -d)}; PORT=${PORT:-8798}; mkdir -p "$OUT"
export TWIG_HOME="$OUT" TWIG_DB="$OUT/twig.db"
(cd host && python3 -c "from twig.system import System; print(System().identity.add_user('ana', ['approver']))") > "$OUT/token.txt"
(cd host && exec python3 -m twig serve --sim 1 --port "$PORT" > "$OUT/server.log" 2>&1) & PID=$!
trap 'kill $PID 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep 0.2; done
NODE_PATH=${NODE_PATH:-$(npm root -g)} node scripts/flightdeck-check.js "$OUT" "http://127.0.0.1:$PORT/"
echo "screenshots: $OUT"
