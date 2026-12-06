"""Causal investigation of deadline misses. Deterministic: every cause is a measurement with trace references.

For each TWIG miss marker the investigator measures, over the missed cycle [marker - duration, marker]:
  overrun      the loop's own RUNNING time exceeds its budget
  preemption   another thread ran on the loop's CPU while the loop was READY (kev.explain_miss);
               `config_hint` is set when the culprit has a HIGHER priority than the loop (a scheduling-configuration question)
  ipc_server   the loop was in REPLY wait on a server (ipc.reconstruct): queue wait vs server hold, server identity
  nested_wait  that server was itself blocked in a synchronous call while holding the loop's request
  blocked      other blocking state (mutex/condvar/...) from the loop's state events
  interrupt    interrupt time inside the cycle
Each cause carries its measured nanoseconds, its share of the excess time, and evidence references.
When the trace cannot place the cycle or covers < 90 % of it, the verdict is INCONCLUSIVE; nothing is inferred.
No language model takes part in this module.
"""
from __future__ import annotations
import pathlib

from . import kev, ipc, spine

MIN_SHARE = 0.25       # a cause must explain at least this share of the excess time to be listed as contributing


def _ns(tr, c):
    return c * 1e9 / tr.cps


def investigate(path: str) -> dict:
    d = pathlib.Path(path)
    evp = spine._find(d, "events.jsonl")
    trp = spine._find(d, "trace.txt.gz", "trace.txt")
    m = spine.manifest(path)
    if not trp:
        return {"run_id": m["run_id"], "provenance_class": m["provenance_class"], "verdict": "INCONCLUSIVE", "misses": [],
                "reason": "no kernel trace in this run: ledger windows show THAT a deadline was missed, not WHY"}
    try:
        L = spine._trace_lines(trp)
        kev.parse(L[:10])
    except (OSError, EOFError) as e:
        return {"run_id": m["run_id"], "provenance_class": m["provenance_class"], "verdict": "INCONCLUSIVE", "misses": [], "reason": f"trace unreadable: {e}"}
    evs, chk = kev.load_ledger(evp) if evp else (None, None)
    res = kev.analyze(L, evs, chk, kev.read_names(pids) if (pids := spine._find(d, "pids.txt")) else {})
    tr = kev.parse(L)
    rec = ipc.reconstruct(L, tr.cps)
    out = []
    for mi in res["misses"]:
        item = {"app": mi.get("app"), "win": mi.get("win"), "cyc": mi.get("cyc"), "t_s": mi.get("t_s"), "excess_ns": mi.get("excess_ns"),
                "dur_ns": mi.get("dur_ns"), "budget_ns": mi.get("budget_ns"), "causes": [], "evidence": [], "ledger": mi.get("ledger")}
        cause = mi.get("cause", {})
        if cause.get("kind") == "undetermined" or "loop" not in mi:
            item.update(verdict="INCONCLUSIVE", reason=cause.get("text", "trace does not place the cycle"))
            out.append(item)
            continue
        excess = max(1, mi["excess_ns"] or 1)
        loop = mi["loop"]
        causes = []
        own = mi.get("loop_running_ns") or 0
        if own > (mi["budget_ns"] or 0):
            causes.append({"kind": "overrun", "ns": own, "share": min(1.0, (own - mi["budget_ns"]) / excess),
                           "text": f"the loop ran {own / 1e6:.2f} ms of its own work (budget {mi['budget_ns'] / 1e6:.2f} ms)", "evidence": ["why.misses.loop_running_ns"]})
        for o in mi.get("others", [])[:3]:
            ready = o.get("ran_while_loop_ready_ns") or 0
            if ready:
                hi = (o.get("prio") or 0) > (loop.get("prio") or 0)
                causes.append({"kind": "preemption", "ns": ready, "share": min(1.0, ready / excess), "thread": {k: o[k] for k in ("pid", "tid", "name", "prio")},
                               "config_hint": ("culprit priority %s is above the loop's %s: ordering is a configuration decision" % (o.get("prio"), loop.get("prio"))) if hi
                               else "culprit priority is not above the loop's: lower-priority execution while the loop was READY (check priority inheritance / runmask)",
                               "text": f"{o['name']} (prio {o['prio']}) ran {ready / 1e6:.2f} ms while the loop was READY", "evidence": [f"trace segments cpu {mi['cpu']}, pid {o['pid']} tid {o['tid']}"]})
        # IPC: transactions whose client is the loop and that overlap the cycle
        t1 = mi["t_s"] * tr.cps if mi.get("t_s") else None
        if t1:
            w0 = t1 - mi["dur_ns"] * tr.cps / 1e9
            for tx in rec["transactions"]:
                c = tx["client"]
                if (c["pid"], c["tid"]) != (loop["pid"], loop["tid"]) or tx["t_reply"] < w0 or tx["t_send"] > t1:
                    continue
                lat = _ns(tr, min(tx["t_reply"], t1) - max(tx["t_send"], w0))
                nested = [n for n in rec["transactions"] if (n["client"]["pid"], n["client"]["tid"]) == (tx["server"]["pid"], tx["server"]["tid"])
                          and tx["t_recv"] <= n["t_send"] <= tx["t_reply"]]
                kind = "nested_wait" if nested else "ipc_server"
                cs = {"kind": kind, "ns": round(lat), "share": min(1.0, lat / excess), "server": tx["server"],
                      "queue_wait_ns": round(_ns(tr, tx["t_recv"] - tx["t_send"])), "server_hold_ns": round(_ns(tr, tx["t_reply"] - tx["t_recv"])),
                      "text": f"the loop waited {lat / 1e6:.2f} ms for a reply from pid {tx['server']['pid']}" + (f", which was itself waiting on {len(nested)} nested call(s)" if nested else ""),
                      "evidence": [f"{trp.name}:lines={tx['lines']}"] + [f"{trp.name}:lines={n['lines']}" for n in nested[:2]]}
                causes.append(cs)
        for st, ns in (mi.get("loop_states_ns") or {}).items():
            if st not in ("READY",) and st not in ipc_states():
                causes.append({"kind": "blocked", "state": st, "ns": ns, "share": min(1.0, ns / excess), "text": f"the loop was {st} for {ns / 1e6:.2f} ms", "evidence": ["loop state events"]})
        if (mi.get("interrupts_ns") or 0) / excess >= MIN_SHARE:
            causes.append({"kind": "interrupt", "ns": mi["interrupts_ns"], "share": min(1.0, mi["interrupts_ns"] / excess), "text": f"{mi['interrupts_ns'] / 1e6:.2f} ms in interrupts on CPU {mi['cpu']}", "evidence": ["INT_ENTR/INT_EXIT"]})
        causes = sorted([c for c in causes if c["share"] >= MIN_SHARE], key=lambda c: -c["share"])
        item["causes"] = causes
        if causes:
            item.update(verdict="DIAGNOSED", primary=causes[0]["kind"], summary=causes[0]["text"])
        else:
            item.update(verdict="INCONCLUSIVE", reason=f"no measured cause explains {MIN_SHARE:.0%} of the {excess / 1e6:.2f} ms excess")
        out.append(item)
    return {"run_id": m["run_id"], "provenance_class": m["provenance_class"], "analysis_version": spine.ANALYSIS_VERSION,
            "verdict": "DIAGNOSED" if out and all(x["verdict"] == "DIAGNOSED" for x in out) else ("INCONCLUSIVE" if out else "NO_MISSES"), "misses": out,
            "trace_events": res["trace"]["events"], "ignored_lines": res["trace"]["ignored_lines"]}


def ipc_states():
    return kev.IPC_STATES
