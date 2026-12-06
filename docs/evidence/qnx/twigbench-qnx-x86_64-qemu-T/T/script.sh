#!/bin/sh
set -u
B="$1"; O="$2"
mkdir -p "$O"
# LOADPRIO is used only by the scenarios that start an interference load
PRIO="${TWIG_PRIO:-40}"
# shellcheck disable=SC2034
LOADPRIO="${TWIG_LOADPRIO:-60}"
export TWIG_EVENTS="$O/events.jsonl"
uname -a > "$O/uname.txt" 2>/dev/null
"$B/twigd" -o "$O/events.jsonl" > "$O/twigd.log" 2>&1 &
TWIGD=$!
"$B/twigctl" wait 300
ctl() { name="$1"; shift; "$B/twigctl" "$@" > "$O/ctl-$name.json" 2>&1; }
# Workloads are stated as a share of the cycle budget, calibrated on THIS
# machine (absolute MPC horizons overrun on one CPU and not on another).
CAL100=$("$B/ecu_thermal" -H 100 2>> "$O/calibration.jsonl")
hp() { echo $((CAL100 * $1 / 100)); }
TL=""; TP=""; TLP=""
if [ "$(uname -s)" = QNX ]; then
  TL=$(command -v tracelogger 2>/dev/null)
  if [ -z "$TL" ] && [ -x "$B/tracelogger" ]; then TL="$B/tracelogger"; fi
  TP=$(command -v traceprinter 2>/dev/null)
  if [ -z "$TP" ] && [ -x "$B/traceprinter" ]; then TP="$B/traceprinter"; fi
fi
if [ -n "$TL" ]; then
  echo "tracelogger: $TL" > "$O/trace.out"
  "$TL" -w -n 0 -s 9 -f "$O/trace.kev" > "$O/tracelogger.log" 2>&1 & TLP=$!
  "$B/twigctl" wait 1000
else
  echo "skipped: no kernel trace here (needs QNX and tracelogger; this is $(uname -s))" > "$O/trace.out"
fi
echo "$TWIGD twigd" > "$O/pids.txt"
"$B/ecu_thermal" -p $PRIO -c 0 -d 7 > "$O/app.out" 2>&1 & APP=$!
echo "$APP ecu_thermal" >> "$O/pids.txt"
"$B/twigctl" wait 1000
ctl set-horizon set mpc_horizon "$(hp 50)"
ctl set-ctl set ctl mpc
"$B/twigload" -p $LOADPRIO -c 0 -b 3000 -i 20 -j 15 -d 4 > "$O/load.out" 2>&1 & L=$!
echo "$L twigload" >> "$O/pids.txt"
wait $L
wait $APP
if [ -n "$TLP" ]; then
  wait $TLP; echo "tracelogger exit $?" >> "$O/trace.out"
  if [ -n "$TP" ] && [ -s "$O/trace.kev" ]; then
    "$TP" -n -f "$O/trace.kev" -o "$O/trace.txt" > "$O/traceprinter.log" 2>&1
    echo "traceprinter: $TP exit $?" >> "$O/trace.out"
  else
    echo "traceprinter: not run on the target; trace.kev left for the host" >> "$O/trace.out"
  fi
fi

"$B/twigctl" flags > "$O/final_flags.json" 2>&1
"$B/twigctl" status > "$O/final_status.json" 2>&1
"$B/twigctl" clients > "$O/final_clients.json" 2>&1
kill -CONT $TWIGD 2>/dev/null
kill $TWIGD 2>/dev/null
wait $TWIGD 2>/dev/null
exit 0
