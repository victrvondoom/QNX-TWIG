set -u
B="$1"; O="$2"
mkdir -p "$O"
PRIO="${TWIG_PRIO:-40}"; LOADPRIO="${TWIG_LOADPRIO:-60}"
export TWIG_EVENTS="$O/events.jsonl"
uname -a > "$O/uname.txt" 2>/dev/null
"$B/twigd" -o "$O/events.jsonl" > "$O/twigd.log" 2>&1 &
TWIGD=$!
"$B/twigctl" wait 300
ctl() { name="$1"; shift; "$B/twigctl" "$@" > "$O/ctl-$name.json" 2>&1; }
"$B/ecu_thermal" -p $PRIO -d 16 > "$O/app.out" 2>&1 & APP=$!
"$B/twigctl" wait 1500
ctl set-ctl set ctl mpc
for h in 400 800 1200 1600 2000 2400 2800 3200 3600 4000 4500 5000 6000; do
  ctl set-h$h set mpc_horizon $h
  "$B/twigctl" wait 1000
done
ctl reenable set ctl mpc
wait $APP

"$B/twigctl" flags > "$O/final_flags.json" 2>&1
"$B/twigctl" status > "$O/final_status.json" 2>&1
"$B/twigctl" clients > "$O/final_clients.json" 2>&1
kill -CONT $TWIGD 2>/dev/null
kill $TWIGD 2>/dev/null
wait $TWIGD 2>/dev/null
exit 0
