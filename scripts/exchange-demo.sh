#!/usr/bin/env bash
# TWIG Exchange in about a minute, on Linux, with no QNX and no network.
#
# Two people, each with their own TWIG installation (a separate TWIG_HOME):
#   alice  packages her EMA-vs-Kalman experiment as a capsule,
#   bob    checks it, imports it, and reads the explanation.
# Then three forgeries are tried, and all three are refused.
#
# The evidence is the committed linux-sim run (docs/evidence/sim/demo-linux-sim):
# a SIMULATION, not QNX. Nothing is published; everything stays in a temp dir.
set -euo pipefail
cd "$(dirname "$0")/../host"
W=${W:-$(mktemp -d)}; mkdir -p "$W"
export TWIG_GITHUB_TOKEN=          # never publish from the demo
unset TWIG_DB
EV=../docs/evidence/sim/demo-linux-sim/events.jsonl
CAP="$W/kalman.twig-capsule.json"
j() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
step() { printf '\n\033[1m%s\033[0m\n' "$*"; }

step "1. alice: preview exactly what would be shared"
TWIG_HOME="$W/alice" python3 -m twig exchange preview "$EV" --exp ab-kalman --publisher alice \
  | j "'  ' + d['execution'] + '\n  ' + dict(d['shared'])['ledger lines disclosed'] + ' ledger lines disclosed; raw telemetry ' + dict(d['shared'])['raw per-window telemetry']"

step "2. alice: create the capsule (one JSON file; nothing is sent anywhere)"
#    --location is opt-in: a city she declares, rounded to 0.1 degree, shown to recipients as declared
TWIG_HOME="$W/alice" python3 -m twig exchange create "$EV" --exp ab-kalman --publisher alice --out "$CAP" \
  --location "Chennai@13.08,80.27" | j "'  ' + d['capsule_id'] + '  ->  ' + d['exported']"

step "3. anyone: verify it without importing (digest, hash chain, verdict recomputed from the evidence)"
python3 -m twig exchange verify "$CAP" \
  | j "'  ok=%s  integrity=%s  chain=%s  recomputed=%s  ran on=%s' % (d['ok'], d['integrity'], d['chain'], d['rederived'], d['source'])"

step "4. bob: import it on his own installation, then ask what it says"
TWIG_HOME="$W/bob" python3 -m twig exchange import "$CAP" | j "'  state: ' + d['state']"
TWIG_HOME="$W/bob" python3 -m twig exchange explain latest | fold -s -w 100 | sed 's/^/  /'

refused() {  # $1 = label, $2 = file
  if out=$(python3 -m twig exchange verify "$2"); then
    echo "  NOT REFUSED: $1"; exit 1
  fi
  echo "$out" | j "'  REFUSED (' + '$1' + '): ' + d['reasons'][0]"
}
step "5. three forgeries, all refused"
sed 's/"SHIP_TREATMENT"/"KEEP_CONTROL"/' "$CAP" > "$W/edited.json"
refused "verdict edited" "$W/edited.json"
python3 -c "import json,sys; from twig import capsule as C; c=json.load(open(sys.argv[1])); c['statistical_result']['verdict']='KEEP_CONTROL'; print(C.dumps_pretty(C.seal(c)), end='')" "$CAP" > "$W/resealed.json"
refused "verdict edited AND digest resealed" "$W/resealed.json"
python3 -c "import json,sys; from twig import capsule as C; c=json.load(open(sys.argv[1])); c['execution_status'].update(source='qnx_target', is_simulated=False); print(C.dumps_pretty(C.seal(c)), end='')" "$CAP" > "$W/relabelled.json"
refused "simulation relabelled as QNX" "$W/relabelled.json"

step "Next: reproduce it in the console (bob's installation, one simulated target)"
cat <<EOF
  cd host
  TWIG_HOME=$W/bob python3 -m twig user add bob --role approver     # prints a sign-in token
  TWIG_HOME=$W/bob python3 -m twig serve --sim 1                    # http://127.0.0.1:8765 -> Exchange
  Open the received capsule -> Check compatibility -> Reproduce: the run waits for an approver.
EOF
