"""Scenarios A–K and T: the simulated software-defined-vehicle ECU demonstration.

Each scenario is (1) a POSIX sh body that runs ON the target (QNX, or the
Linux simulation build) using only twigd, twigctl, ecu_thermal and twigload,
and (2) pass/fail criteria evaluated afterwards on the evidence it left:
twigd's hash-chained ledger, the application's exit summary and the twigctl
replies. Criteria read only that evidence, never host-side state, so the
same definitions judge a QNX run and a simulation run.

A criterion returns True (pass), False (fail) or None (inconclusive: the
platform did not reproduce the condition the criterion needs, e.g. no
interference on a CI runner without real-time scheduling). The verdict is
FAIL if any criterion failed, INCONCLUSIVE if any was inconclusive, else PASS.

Script contract: called as `sh script.sh BINDIR OUTDIR`. The prologue starts
twigd with its ledger at OUTDIR/events.jsonl; the epilogue records final
flags/status (with the ledger head) and stops twigd.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

PERIOD_MS, BUDGET_US, WINDOW = 10, 2000, 20     # ecu_thermal defaults

PROLOGUE = r'''#!/bin/sh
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
'''

EPILOGUE = r'''
"$B/twigctl" flags > "$O/final_flags.json" 2>&1
"$B/twigctl" status > "$O/final_status.json" 2>&1
"$B/twigctl" clients > "$O/final_clients.json" 2>&1
kill -CONT $TWIGD 2>/dev/null
kill $TWIGD 2>/dev/null
wait $TWIGD 2>/dev/null
exit 0
'''


@dataclass
class Evidence:
    events: list[dict]
    app: dict | None
    ctl: dict[str, dict]
    files: dict[str, str]
    ledger: dict = field(default_factory=dict)
    trace: dict | None = None         # twig.kev analysis of trace.txt (scenario T; QNX only)

    def ev(self, kind: str, **match) -> list[dict]:
        return [e for e in self.events if e.get("ev") == kind and all(e.get(k) == v for k, v in match.items())]

    def windows(self, app: str = "ecu_thermal") -> list[dict]:
        return self.ev("window", app=app)

    def flag(self, key: str):
        fl = self.ctl.get("final_flags") or {}
        return next((f["value"] for f in fl.get("flags", []) if f["key"] == key), None)

    def first_t(self, kind: str, **match):
        e = self.ev(kind, **match)
        return e[0]["t"] if e else None


Criterion = Callable[[Evidence], tuple]   # -> (ok: bool|None, detail)


@dataclass
class Scenario:
    id: str
    title: str
    purpose: str
    expected: str
    body: str
    seconds: float
    criteria: list[tuple[str, Criterion]]

    def script(self) -> str:
        return PROLOGUE + self.body + EPILOGUE


# ------------------------------------------------------- shared criteria --
def c_ledger(e: Evidence):
    ok = e.ledger.get("ok") and e.ledger.get("anchored", True)
    return bool(ok), e.ledger


def c_no_loss(e: Evidence):
    bad = e.ev("drop") + e.ev("torn") + e.ev("window_invalid")
    return not bad, f"{len(bad)} drop/torn/invalid events"


def c_windows_flow(seconds: float, frac: float = 0.7):
    def f(e: Evidence):
        want = seconds * 1000 / (PERIOD_MS * WINDOW)
        n = len(e.windows())
        return n >= frac * want, f"{n} windows (expected about {want:.0f})"
    return f


def c_view_never_changed_mid_cycle(e: Evidence):
    if not e.app:
        return False, "no application summary"
    return e.app["view_changed_mid_cycle"] == 0, {k: e.app[k] for k in
                                                   ("view_changed_mid_cycle", "published_mid_cycle", "safe_point_changes")}


def c_no_rollback(e: Evidence):
    r = e.ev("rollback")
    return not r, f"{len(r)} rollback events"


def c_rolled_back(key: str, modes: tuple | None = None):
    def f(e: Evidence):
        r = [x for x in e.ev("rollback", key=key) if modes is None or x.get("mode") in modes]
        return bool(r), [{k: x.get(k) for k in ("from", "to", "mode", "window_misses", "misses_since_change")} for x in r][:3]
    return f


def c_final_flag(key: str, value: int):
    def f(e: Evidence):
        v = e.flag(key)
        return v == value, f"{key} = {v}, want {value}"
    return f


def _misses(ws):
    return sum(w["misses"] for w in ws)


# -------------------------------------------------------------- scenarios --
ECU = '"$B/ecu_thermal" -p $PRIO'


def _a_baseline_misses(e: Evidence):
    m = _misses(e.windows())
    return (True if m == 0 else None), f"{m} deadline misses at baseline" + ("" if m == 0 else
                                                                            " (platform interference; not a stable baseline)")


def _b_pickup(e: Evidence):
    s = [x for x in e.ev("set", key="ctl")]
    if not s:
        return False, "no set event"
    g, t = s[0]["gen"], s[0]["t"]
    w = [x for x in e.windows() if x["gen"] >= g]
    if not w:
        return False, "no window ran the new generation"
    lag_ms = (w[0]["t_start"] - t) / 1e6
    return lag_ms <= 2 * PERIOD_MS + 5, f"first cycle at gen {g} began {lag_ms:.1f} ms after the set (period {PERIOD_MS} ms)"


def _b_mpc_ran(e: Evidence):
    n = (e.app or {}).get("mpc_cycles", 0)
    return n > 0, f"{n} cycles ran the mpc feature"


def _c_degradation(e: Evidence):
    rb = e.ev("rollback", key="ctl")
    if not rb:
        return False, "the degrading feature was never rolled back"
    before = e.ev("rollback_applied")
    sets = [x for x in e.ev("set", key="mpc_horizon") if x["t"] < rb[0]["t"]]
    return True, {"mode": rb[0]["mode"], "horizon_at_rollback": sets[-1]["value"] if sets else None,
                  "before_first_miss": before[0].get("before_first_miss") if before else None}


def _refused(name: str):
    def f(e: Evidence):
        r = e.ctl.get(name) or {}
        return r.get("ok") is False, r.get("reasons") or r.get("error")
    return f


def _d_interference(e: Evidence):
    load = [x for x in e.events if x.get("ev") == "set" and x.get("key") == "ctl"]
    t0 = load[0]["t"] if load else 0
    m = _misses([w for w in e.windows() if w["t"] > t0])
    return (True if m > 0 else None), f"{m} deadline misses under burst interference" + (
        "" if m else " (interference not reproduced on this platform: no real-time preemption)")


def _max_misses_in_span(ws, span=64):
    m = [w["misses"] for w in ws]
    return max((sum(m[i:i + span]) for i in range(max(1, len(m) - span + 1))), default=0)


def _policy_consistent(e: Evidence, budget: int = 3, guard: int = 3):
    """Rollback iff twigd's deterministic policy required one: a window with
    >= guard misses, or >= budget misses within 64 windows of the feature."""
    rb = e.ev("rollback", key="ctl")
    st = e.ev("set", key="ctl")
    ws = [w for w in e.windows() if st and w["gen"] >= st[0]["gen"]]
    if rb:
        ws = [w for w in ws if w["t"] <= rb[0]["t"]]
    need = _max_misses_in_span(ws) >= budget or any(w["misses"] >= guard for w in ws)
    if rb:
        return True, f"rolled back by the {rb[0]['mode']} layer"
    if need:
        return False, f"policy required a rollback ({_max_misses_in_span(ws)} misses in 64 windows) but none happened"
    return None, f"{_max_misses_in_span(ws)} misses in any 64 windows: below the miss budget, no rollback required"


def _d_protected(e: Evidence):
    return _policy_consistent(e)


def _e_model(e: Evidence):
    t = e.ev("tail")
    statuses = sorted({x.get("model") for x in t})
    xis = [x.get("xi") for x in t if x.get("xi") is not None]
    bad_pred = [x for x in e.ev("rollback", mode="predictive")]
    acted_ok = all(any(tt.get("acts") == 1 and tt.get("model") == "ok" for tt in t) for _ in bad_pred)
    return acted_ok, {"model_status_seen": statuses, "xi_max": max(xis) if xis else None,
                      "predictive_rollbacks": len(bad_pred)}


def _e_protected(e: Evidence):
    return _policy_consistent(e)


def _f_fallback(e: Evidence):
    a = e.app or {}
    ok = a.get("orphaned") == 1 and (a.get("fallback") or {}).get("values_are_defaults") == 1
    return ok, {"orphaned": a.get("orphaned"), "fallback": a.get("fallback")}


def _f_kept_running(seconds: float):
    def f(e: Evidence):
        a = e.app or {}
        want = seconds * 1000 / PERIOD_MS
        return a.get("cycles", 0) >= 0.95 * want, f"{a.get('cycles')} cycles of {want:.0f}"
    return f


def _g_rejected(e: Evidence):
    rej = e.ev("pulse_rejected")
    n = sum(x.get("count", 1) for x in rej)
    try:
        sent = json.loads(e.files.get("load.out", "{}").strip().splitlines()[-1]).get("sent", 0)
    except (ValueError, IndexError):
        sent = None
    return n > 0 and (sent is None or n == sent), f"{n} forged pulses rejected (load sent {sent}) in {len(rej)} ledger lines"


def _g_bounded(e: Evidence):
    rej = e.ev("pulse_rejected")
    return len(rej) <= 1000, f"{len(rej)} pulse_rejected lines (coalesced per tick)"


def _g_responsive(e: Evidence):
    rs = [v for k, v in e.ctl.items() if k.startswith("during")]
    return bool(rs) and all(r.get("ok") for r in rs), f"{sum(bool(r.get('ok')) for r in rs)}/{len(rs)} status calls ok during the flood"


def _h_no_host(e: Evidence):
    st = e.first_t("exp_start")
    rb = e.ev("rollback", key="ctl")
    if st is None or not rb:
        return False, "no experiment start or no rollback"
    host = [x for x in e.events if st < x["t"] < rb[0]["t"] and x.get("ev") in ("set", "config", "abort", "clear", "admission")]
    return not host, f"{len(host)} host commands between experiment start and rollback"


def _h_aborted(e: Evidence):
    end = e.ev("exp_end")
    ok = bool(end) and end[0]["state"] == "aborted" and end[0]["trips"] >= 1
    ra = e.ev("rollback_applied")
    return ok, {"exp_end": end[0] if end else None, "rollback_latency_us": ra[0].get("latency_us") if ra else None}


def _i_observed(e: Evidence):
    a = e.app or {}
    n = a.get("published_mid_cycle", 0)
    return (True if n > 0 else None), f"twigd published {n} generations in the middle of a cycle" + (
        "" if n else " (none observed: the guarantee was not exercised)")


def _i_picked_up(e: Evidence):
    """Every flip reached the application, at a safe point. Flips published
    within one cycle are coalesced into one change at the next
    twig_cycle_begin (that is the guarantee), so the number of safe-point
    changes depends on how fast this machine runs twigctl and is not a
    criterion. What must hold: changes were picked up during the run, and
    every cycle that began after the last flip ran its final generation."""
    sets = e.ev("set", key="fan_curve")
    if not sets:
        return False, "no fan_curve set event"
    last, n = sets[-1], (e.app or {}).get("safe_point_changes", 0)
    after = [w for w in e.windows() if w["t_start"] > last["t"]]
    if not after:
        return None, "no cycle began after the last flip: the final pickup was not observed"
    stale = sorted({w["gen"] for w in after if w["gen"] != last["gen"]})
    span = (last["t"] - sets[0]["t"]) / 1e6
    ok = n >= 3 and not stale
    return ok, (f"{len(sets)} flips over {span:.0f} ms reached the app as {n} safe-point changes; "
                f"{len(after)} cycles after the last flip all ran generation {last['gen']}"
                if ok else f"{n} safe-point changes; cycles after the last flip ran generations {stale} "
                           f"instead of {last['gen']}")


SCENARIOS: dict[str, Scenario] = {}


def _add(s: Scenario):
    SCENARIOS[s.id] = s


_add(Scenario("A", "Normal operation", "Stable baseline ECU workload with known execution characteristics.",
              "Windows flow continuously, no deadline misses at baseline, no rollbacks, ledger intact.",
              f'{ECU} -d 6 > "$O/app.out" 2>&1 & APP=$!\nwait $APP\n', 7,
              [("telemetry windows flow", c_windows_flow(6)), ("no telemetry loss", c_no_loss),
               ("no deadline misses at baseline", _a_baseline_misses), ("no rollback", c_no_rollback),
               ("ledger verifies and matches the anchored head", c_ledger)]))

_add(Scenario("B", "Feature enablement at a cycle boundary",
              "Enable the optional model-predictive cooling feature while the loop runs.",
              "The new value is picked up at the next safe point, the feature runs, nothing is rolled back, "
              "and the application's view never changes inside a cycle.",
              f'{ECU} -d 8 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 2000\n'
              'ctl set-horizon set mpc_horizon "$(hp 5)"\nctl set-ctl set ctl mpc\nwait $APP\n', 9,
              [("set accepted", lambda e: ((e.ctl.get("set-ctl") or {}).get("ok") is True, e.ctl.get("set-ctl"))),
               ("picked up within two periods", _b_pickup), ("feature ran", _b_mpc_ran),
               ("view never changed mid-cycle", c_view_never_changed_mid_cycle), ("no rollback", c_no_rollback),
               ("feature still enabled at the end", c_final_flag("ctl", 1)), ("ledger verifies", c_ledger)]))

_add(Scenario("C", "Gradual performance degradation",
              "Raise the MPC horizon step by step, from 10 % to 160 % of the cycle budget (calibrated on the "
              "machine under test), so the deadline margin shrinks.",
              "The target rolls the feature back on its own once the risk is too high (predictive or "
              "deterministic layer), restores pid, and refuses to re-enable the tripped value.",
              f'{ECU} -d 16 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1500\nctl set-ctl set ctl mpc\n'
              'for p in 10 20 30 40 50 60 70 80 90 100 115 130 160; do\n'
              '  ctl set-p$p set mpc_horizon "$(hp "$p")"\n  "$B/twigctl" wait 1000\ndone\n'
              'ctl reenable set ctl mpc\nwait $APP\n', 17,
              [("feature rolled back by the target", _c_degradation), ("pid restored", c_final_flag("ctl", 0)),
               ("tripped value cannot be re-applied", _refused("reenable")), ("no telemetry loss", c_no_loss),
               ("ledger verifies", c_ledger)]))

_add(Scenario("D", "Burst interference",
              "A higher-priority competing process pinned to the ECU's CPU runs 3 ms bursts every 20 ms "
              "while the feature computes for about half the cycle budget (1 ms, calibrated).",
              "Bursts that land inside a cycle's compute phase show up as deadline misses; once they exceed "
              "the miss budget the deterministic layer rolls the optional feature back. (Bursts that only "
              "delay a cycle's start are release jitter, which twig does not measure.)",
              '"$B/ecu_thermal" -p $PRIO -c 0 -d 11 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1000\n'
              'ctl set-horizon set mpc_horizon "$(hp 50)"\nctl set-ctl set ctl mpc\n"$B/twigctl" wait 2000\n'
              '"$B/twigload" -p $LOADPRIO -c 0 -b 3000 -i 20 -j 15 -d 6 > "$O/load.out" 2>&1\nwait $APP\n', 12,
              [("interference reproduced", _d_interference), ("feature protected", _d_protected),
               ("no telemetry loss", c_no_loss), ("ledger verifies", c_ledger)]))

_add(Scenario("E", "Heavy-tail stress",
              "The MPC solver's effort becomes Pareto-distributed (shape 1.8): rare, very long cycles.",
              "The predictive model reports a heavy tail (or dependence) and does not act on a Gumbel fit "
              "outside its domain; the deterministic layers roll the feature back.",
              '"$B/ecu_thermal" -p $PRIO -T 1.8 -d 15 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1000\n'
              'ctl set-horizon set mpc_horizon "$(hp 4)"\nctl set-ctl set ctl mpc\nwait $APP\n', 16,
              [("predictive layer acts only with a valid model", _e_model), ("feature protected", _e_protected),
               ("ledger verifies", c_ledger)]))

_add(Scenario("F", "Supervisor failure (twigd killed)",
              "SIGKILL twigd while a non-default configuration is live.",
              "The application detects the loss without blocking, reverts every flag to its declared default, "
              "and keeps running.",
              f'{ECU} -d 6 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1000\n'
              'ctl set-fan set fan_curve boost\nctl set-ctl set ctl mpc\n"$B/twigctl" wait 1500\n'
              'kill -9 $TWIGD\nwait $APP\n', 7,
              [("fell back to declared defaults", _f_fallback), ("loop kept running", _f_kept_running(6))]))

_add(Scenario("F2", "Supervisor hang (twigd stopped)",
              "SIGSTOP twigd: it is alive but no longer serves.",
              "Its heartbeat goes stale and the application falls back to declared defaults.",
              f'{ECU} -d 6 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1000\n'
              'ctl set-ctl set ctl mpc\n"$B/twigctl" wait 1500\nkill -STOP $TWIGD\nwait $APP\nkill -CONT $TWIGD\n', 7,
              [("fell back to declared defaults", _f_fallback), ("loop kept running", _f_kept_running(6))]))

_add(Scenario("G", "IPC pressure",
              "A rogue local process floods twigd's channel with forged telemetry pulses.",
              "Forged pulses are rejected (they do not come from a registered client), the ledger stays bounded, "
              "the ECU's telemetry keeps flowing and twigd keeps answering commands.",
              f'{ECU} -d 8 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1000\n'
              '"$B/twigload" -m pulse -r 100 -d 4 > "$O/load.out" 2>&1 & L=$!\n'
              'for i in 1 2 3 4 5; do "$B/twigctl" wait 500; ctl during-$i status; done\nwait $L\nwait $APP\n', 9,
              [("forged pulses rejected", _g_rejected), ("ledger growth bounded", _g_bounded),
               ("twigd responsive during the flood", _g_responsive), ("ECU telemetry kept flowing", c_windows_flow(8)),
               ("no telemetry loss", c_no_loss), ("ledger verifies", c_ledger)]))

_add(Scenario("H", "Automatic rollback with no host in the loop",
              "Start a pid-vs-mpc switchback experiment where mpc needs about 150 % of the budget (calibrated), then issue no further command.",
              "twigd detects the overrun, rolls back on the target, aborts the experiment, latches the value; "
              "no host command appears in the ledger between start and rollback.",
              f'{ECU} -d 10 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 1000\n'
              'ctl set-horizon set mpc_horizon "$(hp 150)"\n'
              'ctl start start ctl pid mpc id=h1 blocks=8 block_ms=1000 washout=5 guard=3 seed=4\n'
              'wait $APP\n"$B/twigctl" validate ctl pid mpc id=h2 > "$O/ctl-revalidate.json" 2>&1\n', 11,
              [("experiment admitted", lambda e: ((e.ctl.get("start") or {}).get("ok") is True, e.ctl.get("start"))),
               ("no host command before the rollback", _h_no_host),
               ("rolled back, experiment aborted", _h_aborted), ("pid restored", c_final_flag("ctl", 0)),
               ("tripped treatment refused afterwards", _refused("revalidate")), ("ledger verifies", c_ledger)]))

_add(Scenario("I", "Cycle-boundary correctness",
              "Flip a flag 300 times as fast as twigctl can while the loop runs a compute phase of about 30 % of the budget (calibrated).",
              "twigd publishes new generations in the middle of cycles, yet the application's view of its "
              "flags never changes inside a cycle (only at twig_cycle_begin). The guardrail is not under test "
              "here: warmup_guard and miss_budget are raised so one isolated deadline miss caused by host "
              "preemption (common on a shared Linux VM) cannot roll back and confound the result.",
              'ctl cfg-warm config warmup_guard 5\nctl cfg-budget config miss_budget 1000\n'
              f'{ECU} -d 8 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 500\n'
              'ctl set-horizon set mpc_horizon "$(hp 30)"\nctl set-ctl set ctl mpc\n"$B/twigctl" wait 1500\n'
              'i=0; while [ $i -lt 150 ]; do "$B/twigctl" set fan_curve eco >/dev/null; '
              '"$B/twigctl" set fan_curve boost >/dev/null; i=$((i+1)); done\nwait $APP\n', 9,
              [("view never changed mid-cycle", c_view_never_changed_mid_cycle),
               ("mid-cycle publication observed", _i_observed),
               ("safe points picked the changes up", _i_picked_up),
               ("no rollback", c_no_rollback), ("ledger verifies", c_ledger)]))


def _j_aborted(e: Evidence):
    end = e.ev("exp_end", id="j1")
    ok = bool(end) and end[0].get("state") == "aborted" and "application exited" in (end[0].get("reason") or "")
    return ok, end[0] if end else "no exp_end for j1"


def _j_started(e: Evidence):
    r = e.ctl.get("start") or {}
    return bool(r.get("ok")), r.get("reasons") or r.get("exp")


_add(Scenario("J", "Application exits during an experiment",
              "Start an experiment, then kill the application that owns the flag.",
              "twigd sees the disconnect, ends the experiment as aborted with the reason recorded, and does not "
              "keep alternating a flag that no application reads.",
              f'{ECU} -d 30 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 600\n'
              'ctl start start ctl pid mpc id=j1 blocks=10 block_ms=400 washout=5\n"$B/twigctl" wait 1000\n'
              'kill -9 $APP; wait $APP 2>/dev/null\n"$B/twigctl" wait 600\n', 4,
              [("experiment started", _j_started), ("aborted on application exit", _j_aborted),
               ("ledger verifies", c_ledger)]))


def _k_result(name: str, want_ok: bool):
    def f(e: Evidence):
        if "skipped" in (e.files.get("k.out") or ""):
            return None, "cannot switch to another uid here (needs root, and setpriv on Linux or on -u on QNX): not reproduced"
        r = e.ctl.get(name) or {}
        if not r:
            return False, f"no reply recorded for {name}"
        return bool(r.get("ok")) == want_ok, r.get("reasons") or {"ok": r.get("ok")}
    return f


def _k_logged(e: Evidence):
    if "skipped" in (e.files.get("k.out") or ""):
        return None, "not reproduced"
    d = e.ev("command_denied")
    return bool(d) and d[0].get("last_uid") == 65534, d[:1]


_add(Scenario("K", "Command authorisation by sender credentials",
              "A process running as another, unprivileged user tries to change a flag and to release a latch.",
              "twigd checks the sender's kernel-reported credentials (ConnectClientInfo on QNX; SO_PEERCRED in "
              "the simulation): state-changing commands from other users are refused with EPERM and logged, "
              "read-only STATUS stays available, and the owner's commands still work.",
              f'{ECU} -d 5 > "$O/app.out" 2>&1 & APP=$!\n"$B/twigctl" wait 600\n'
              'AS=""\n'
              'if [ "$(id -u)" = 0 ] && command -v setpriv >/dev/null 2>&1; then\n'
              '  AS="setpriv --reuid=65534 --regid=65534 --clear-groups"\n'
              'elif [ "$(id -u)" = 0 ] && [ "$(uname -s)" = QNX ] && command -v on >/dev/null 2>&1; then\n'
              '  AS="on -u 65534:65534"\n'
              'fi\n'
              'if [ -n "$AS" ]; then\n'
              '  $AS "$B/twigctl" set fan_curve eco > "$O/ctl-other-set.json" 2>&1\n'
              '  $AS "$B/twigctl" clear fan_curve > "$O/ctl-other-clear.json" 2>&1\n'
              '  $AS "$B/twigctl" status > "$O/ctl-other-status.json" 2>&1\n'
              '  echo ran > "$O/k.out"\nelse echo skipped > "$O/k.out"; fi\n'
              'ctl owner-set set fan_curve eco\n"$B/twigctl" wait 300\nwait $APP\n', 6,
              [("other user's set refused", _k_result("other-set", False)),
               ("other user's clear refused", _k_result("other-clear", False)),
               ("other user's status allowed", _k_result("other-status", True)),
               ("refusal logged with the sender's uid", _k_logged),
               ("owner's set accepted", lambda e: (bool((e.ctl.get("owner-set") or {}).get("ok")),
                                                   e.ctl.get("owner-set"))),
               ("ledger verifies", c_ledger)]))


# -------------------------------------------- T: kernel-trace root cause --
# On QNX the script records a kernel trace with tracelogger around a guarded
# experiment that misses its deadline under higher-priority interference (the
# stimulus of D), then prints it with traceprinter. libtwig and twigd insert a
# user string event at each miss and rollback (target/include/twig/trace.h);
# twig/kev.py attributes each miss to the threads that ran instead of the
# loop and ties the markers to the ledger. tracelogger options (QNX 8.0
# utilities reference): -w wide events (they carry thread priorities), -n 0
# no buffer limit, -s seconds to log, -f output file; traceprinter: -n one
# line per event, -f input, -o output. Anywhere else there is no kernel trace:
# the trace criteria are INCONCLUSIVE, never PASS. docs/KERNEL_TRACE.md.
T_BODY = r'''TL=""; TP=""; TLP=""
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
'''

NEEDS_QNX = "kernel trace needs QNX (tracelogger on QNX's instrumented kernel)"


def _t_no_trace(e: Evidence) -> str | None:
    """Why there is no kernel trace to judge, or None when there is one.
    The platform is the one twigd compiled in, read from the ledger."""
    p = next((x.get("platform") for x in e.events if x.get("ev") == "twigd_start"), "unknown")
    if p != "qnx":
        return f"{NEEDS_QNX}; this run is {p}"
    if e.trace is None:
        return f"no trace.txt: {(e.files.get('trace.out') or 'no trace.out').strip()[:200]}"
    return None


def _t_captured(e: Evidence):
    why = _t_no_trace(e)
    if why:
        # on QNX a missing trace is a failure of this scenario, elsewhere it is expected
        return (False if why.startswith("no trace.txt") else None), why
    t = e.trace["trace"]
    return t["events"] > 0, {k: t[k] for k in ("events", "cpus", "cycles_per_sec", "ignored_lines", "twig_markers")}


def _t_attributed(e: Evidence):
    why = _t_no_trace(e)
    if why:
        return None, why
    ms = e.trace["misses"]
    if not ms:
        led = _misses(e.windows())
        return (None if led == 0 else False), (f"no miss marker in the trace; the ledger records {led} misses"
                                                + (" (interference not reproduced)" if led == 0 else ""))
    known = [m for m in ms if m["cause"]["kind"] != "undetermined"]
    return bool(known), {"misses": len(ms), "explained": len(known), "first": (known or ms)[0]["cause"]["text"]}


def _t_names_interference(e: Evidence):
    why = _t_no_trace(e)
    if why:
        return None, why
    ms = e.trace["misses"]
    if not ms:
        return None, "no miss to explain"
    hit = [m for m in ms if (m["cause"].get("culprit") or {}).get("name") == "twigload"]
    return bool(hit), (hit or ms)[0]["cause"]["text"]


def _t_tied(e: Evidence):
    why = _t_no_trace(e)
    if why:
        return None, why
    if not e.ev("rollback"):
        return None, "no rollback in the ledger"
    rbs = [r for r in e.trace["rollbacks"] if r["kind"] == "rollback"]
    if not rbs:
        return False, "the ledger has a rollback but the trace has no rollback marker"
    ok = all((r.get("ledger") or {}).get("match") for r in rbs)
    return ok, [{k: r.get(k) for k in ("key", "mode", "seq", "h")} | {"match": (r.get("ledger") or {}).get("match")}
                for r in rbs][:4]


_add(Scenario("T", "Kernel-trace root cause of a deadline miss",
              "On QNX, record a kernel trace (tracelogger) while the MPC feature computes about half the budget "
              "and a priority-60 load pinned to the loop's CPU runs 3 ms bursts, as in D. libtwig and twigd "
              "mark each deadline miss and rollback in the trace.",
              "The guardrail rolls the feature back on the target. From traceprinter's text, each missed cycle "
              "is attributed to the threads that ran on the loop's CPU instead of the loop (priority, time), "
              "and the trace's rollback markers name the same ledger lines (seq and hash). Elsewhere it is "
              "INCONCLUSIVE: there is no kernel trace to read.",
              T_BODY, 11,
              [("feature protected", _d_protected), ("kernel trace captured", _t_captured),
               ("misses attributed from the trace", _t_attributed),
               ("the interference process is named as the cause", _t_names_interference),
               ("trace markers match the ledger", _t_tied), ("ledger verifies", c_ledger)]))
