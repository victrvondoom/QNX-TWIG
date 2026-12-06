"""Flight Deck data: replay documents for the 3D digital twin.

A replay is plain JSON the browser renders. Every document carries `provenance`
(qnx-target | linux-sim | model | fixture) taken from the data itself, never chosen by the UI:
  from_evidence(dir)  TWIG ledger (+ kernel trace if present): real/sim target data, hash chain re-verified here
  from_model(fault)   deterministic scheduling-model run of the vehicle twin: always "model"
Frames hold only fields that exist in the source; a missing measurement is null, never invented.
"""
from __future__ import annotations
import gzip, json, pathlib
from . import ledger, ipc, vehicle, contract as ctr, kev, schedmodel, spine, investigate


def _read(p: pathlib.Path):
    return gzip.open(p, "rt", errors="replace") if p.suffix == ".gz" else open(p, errors="replace")


def _find(d: pathlib.Path, *names):
    for n in names:
        for c in (d / n, *d.glob(f"*/{n}")):
            if c.exists():
                return c
    return None


def from_evidence(path: str) -> dict:
    d = pathlib.Path(path)
    evp = _find(d, "events.jsonl")
    if not evp:
        raise FileNotFoundError(f"no events.jsonl under {path}")
    lines = evp.read_text().splitlines()
    ver = ledger.verify(lines)
    evs = []
    for ln, l in enumerate(lines, 1):
        try:
            e = json.loads(l)
            e["_line"] = ln
            evs.append(e)
        except ValueError:
            pass
    t0 = min((e["t"] for e in evs if "t" in e), default=0)
    ms = lambda t: round((t - t0) / 1e6, 3)
    start = next((e for e in evs if e["ev"] == "twigd_start"), {})
    plat = start.get("platform") or next((e.get("platform") for e in evs if e.get("platform")), "unknown")
    prov = {"qnx": "qnx-target", "linux-sim": "linux-sim"}.get(plat, "unknown")
    frames, markers, sets, budget = [], [], [], {}
    for e in evs:
        k = e["ev"]
        if k == "client" and e.get("budget_ns"):
            budget[e["app"]] = {"budget_ns": e.get("budget_ns"), "period_ns": e.get("period_ns"), "prio": e.get("prio")}
        if k == "window":
            frames.append({"t_ms": ms(e["t"]), "app": e["app"], "gen": e.get("gen"), "misses": e.get("misses"), "max_ns": e.get("max_ns"),
                           "p99_ns": e.get("p99_ns"), "mean_ns": e.get("mean_ns"), "cycles": e.get("cycles"), "ref": f"events.jsonl:{e['_line']}"})
            if e.get("misses"):
                markers.append({"t_ms": ms(e["t"]), "kind": "deadline_miss", "app": e["app"], "detail": {"misses": e["misses"], "max_ns": e.get("max_ns")},
                                "ref": f"events.jsonl:{e['_line']}"})
        elif k in ("rollback", "rollback_applied", "set", "tail", "experiment_start", "experiment_stop", "client", "twigd_stop"):
            markers.append({"t_ms": ms(e["t"]), "kind": k, "app": e.get("app"), "detail": {a: b for a, b in e.items() if a not in ("h", "t", "_line", "ev")},
                            "ref": f"events.jsonl:{e['_line']}"})
    markers.sort(key=lambda m: m["t_ms"])
    out = {"schema": 1, "provenance": prov, "source": str(evp), "ledger": {"ok": ver.get("ok"), "events": ver.get("events"), "head": ver.get("head")},
           "architecture": {"processes": [{"name": a, "role": "critical", "prio": b.get("prio")} for a, b in budget.items()], "edges": []},
           "budget": budget, "frames": frames, "markers": markers, "ipc": None, "why": None}
    tr = _find(d, "trace.txt.gz", "trace.txt")
    if tr:
        L = _read(tr).read().splitlines()
        cps = int(next((x.split()[-1] for x in L[:60] if "TRACE_CYCLES_PER_SEC" in x), 0) or 0) or int(start.get("cycles_per_sec") or 0)
        rec = ipc.reconstruct(L, cps)
        tp = kev.parse(L)
        names = tp.names
        out["architecture"]["processes"] = [{"name": n, "pid": p, "role": "observed"} for p, n in sorted(names.items())] or out["architecture"]["processes"]
        out["architecture"]["edges"] = [{"from": names.get(e["client_pid"], f"pid:{e['client_pid']}"), "to": names.get(e["server_pid"], f"pid:{e['server_pid']}"),
                                         "n": e["n"], "max_us": round(e["max_latency"] / 1000, 1)} for e in rec["edges"]]
        out["ipc"] = {"stats": rec["stats"], "unanswered": len(rec["unanswered"]), "trace_file": tr.name}
    out["manifest"] = spine.manifest(str(d))
    out["provenance"] = out["manifest"]["provenance_class"]           # qnx-qemu stays distinct from qnx-target
    out["execution"] = out["manifest"]["target"]["execution"]
    if tr:
        out["investigation"] = investigate.investigate(str(d))
        out["lanes"] = _lanes(tp, [e for e in evs], t0)
    why = _find(d, "why.json")
    if why:
        w = json.loads(why.read_text())
        out["why"] = {"misses": w.get("misses", []), "trace": w.get("trace"), "file": why.name}
    return out


def _lanes(tp, led, t0_ns, near_ms=40.0, cap=8000):
    """Real per-CPU scheduling segments from the kernel trace, on the deck clock (ms since the first ledger event).
    Only segments within near_ms of a TWIG deadline-miss marker are kept (the full trace has ~10^5); if the markers do
    not align the trace to the ledger the lanes are withheld rather than placed by guess."""
    al = spine.align(tp, led)
    if not al["aligned"] or not tp.cps:
        return {"available": False, "reason": "trace could not be aligned to the ledger clock (no matching TWIG markers)", "alignment": al}
    to_ms = lambda c: (c * 1e9 / tp.cps + al["offset_ns"] - t0_ns) / 1e6
    miss = [to_ms(m["t"]) for m in kev.markers(tp) if m["kind"] == "miss"]
    segs = []
    for cpu, ss in tp.segments.items():
        for s0, s1, pid, tid, prio in ss:
            a_, b_ = to_ms(s0), to_ms(s1)
            if any(a_ <= m + near_ms and b_ >= m - near_ms for m in miss):
                segs.append({"cpu": cpu, "t0": round(a_, 4), "t1": round(b_, 4), "pid": pid, "tid": tid, "prio": prio, "name": tp.names.get(pid, f"pid:{pid}")})
    segs.sort(key=lambda x: x["t0"])
    return {"available": True, "alignment": al, "window_ms": near_ms, "cpus": sorted(tp.segments), "segments": segs[:cap], "truncated": len(segs) > cap}


def from_model(fault: str | None = "fusion_overrun", duration_ms: int = 200) -> dict:
    cfg = vehicle.sched_config(fault)
    res = schedmodel.simulate(cfg, duration_ms)
    audit = schedmodel.audit(res)
    fr = []
    for j in res["jobs"]:
        fr.append({"t_ms": j["finish"] * schedmodel.TICK_US / 1000, "app": j["thread"], "response_us": j["response_us"],
                   "deadline_us": j["deadline_us"], "misses": int(j["response_us"] > j["deadline_us"])})
    markers = [{"t_ms": j["t_ms"], "kind": "deadline_miss", "app": j["app"], "detail": {"response_us": j["response_us"], "deadline_us": j["deadline_us"]}}
               for j in fr if j["misses"]]
    # modelled TWIG guardrail: first miss of the treated loop -> rollback request -> restored (re-simulated without the fault)
    if markers and fault:
        m0 = markers[0]
        markers.append({"t_ms": m0["t_ms"], "kind": "rollback_requested", "app": m0["app"], "detail": {"rule": "model guardrail: first miss"}})
        markers.append({"t_ms": round(m0["t_ms"] + 5, 3), "kind": "rollback_applied", "app": m0["app"], "detail": {"restored": "baseline", "modelled": True}})
    markers.sort(key=lambda m: m["t_ms"])
    return {"schema": 1, "provenance": "model", "source": f"schedmodel:{fault or 'baseline'}", "ledger": None,
            "architecture": vehicle.scene(), "contract": vehicle.contract(), "budget": {}, "frames": fr, "markers": markers, "ipc": None,
            "threads": res["trace"][:4000], "audit": audit, "kpi": res["kpi"], "why": None,
            "disclaimer": "MODEL: deterministic scheduling model of a virtual vehicle; no QNX target involved."}
