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
"$B/ecu_thermal" -p $PRIO -c 0 -d 11 > "$O/app.out" 2>&1 & APP=$!
"$B/twigctl" wait 1000
ctl set-horizon set mpc_horizon "$(hp 50)"
ctl set-ctl set ctl mpc
"$B/twigctl" wait 2000
"$B/twigload" -p $LOADPRIO -c 0 -b 3000 -i 20 -j 15 -d 6 > "$O/load.out" 2>&1
wait $APP

"$B/twigctl" flags > "$O/final_flags.json" 2>&1
"$B/twigctl" status > "$O/final_status.json" 2>&1
"$B/twigctl" clients > "$O/final_clients.json" 2>&1
kill -CONT $TWIGD 2>/dev/null
kill $TWIGD 2>/dev/null
wait $TWIGD 2>/dev/null
exit 0
