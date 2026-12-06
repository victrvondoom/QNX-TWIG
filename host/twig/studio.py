"""`twig` workbench commands: deck, port, ipc, contract, sched, faults, prov, check-supervisor."""
from __future__ import annotations
import argparse, gzip, json, os, pathlib, sys

from . import deck, portability, ipc, contract as ctr, schedmodel, faults, vehicle, provenance, kev

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMANDS = ("deck", "port", "ipc", "contract", "sched", "faults", "prov", "check-supervisor")


def evidence_sources() -> list[dict]:
    """Replayable sources the server may offer: id -> kind. Ids are stable indexes, never client-supplied paths."""
    out = [{"id": "model:baseline", "kind": "model", "label": "Vehicle twin: baseline (MODEL)"},
           {"id": "model:fusion_overrun", "kind": "model", "label": "Vehicle twin: fusion overrun (MODEL)"},
           {"id": "model:cpu_hog", "kind": "model", "label": "Vehicle twin: CPU hog (MODEL)"}]
    for base in (ROOT / "docs" / "evidence", ROOT / "results"):
        if base.is_dir():
            for ev in sorted(base.rglob("events.jsonl")):
                rel = ev.parent.relative_to(ROOT).as_posix()
                plat = "qnx" if "/qnx/" in f"/{rel}/" else "linux-sim" if "/sim/" in f"/{rel}/" else "evidence"
                out.append({"id": "ev:" + rel, "kind": plat, "label": f"{rel}"})
    return out


def load_source(sid: str) -> dict:
    if sid.startswith("model:"):
        f = sid[6:]
        return deck.from_model(None if f == "baseline" else f)
    if sid.startswith("ev:"):
        if sid not in {s["id"] for s in evidence_sources()}:
            raise KeyError("unknown source")
        return deck.from_evidence(str(ROOT / sid[3:]))
    raise KeyError("unknown source")


def _p(prog):
    return argparse.ArgumentParser(prog=f"twig {prog}")


def _out(o):
    print(json.dumps(o, indent=2, default=str))


def main(c: str, rest: list[str]) -> int:
    if c == "deck":
        p = _p("deck")
        p.add_argument("source", nargs="?", default="model:fusion_overrun")
        p.add_argument("--list", action="store_true")
        o = p.parse_args(rest)
        if o.list:
            _out(evidence_sources())
            return 0
        d = deck.from_evidence(o.source) if os.path.isdir(o.source) else load_source(o.source)
        _out(d)
        return 0
    if c == "port":
        p = _p("port")
        p.add_argument("path")
        p.add_argument("--sarif", action="store_true")
        p.add_argument("--linux-macro", action="append", default=[])
        p.add_argument("--fix", action="store_true", help="apply only fixes marked safe (build-flag removals)")
        p.add_argument("--fail-under", type=int, default=0)
        o = p.parse_args(rest)
        if o.fix:
            _out(portability.apply_safe_fixes(o.path))
            return 0
        r = portability.scan_path(o.path, o.linux_macro)
        _out(portability.sarif(r) if o.sarif else r)
        return 1 if r["readiness_score"] < o.fail_under else 0
    if c == "ipc":
        p = _p("ipc")
        p.add_argument("trace")
        o = p.parse_args(rest)
        op = gzip.open if o.trace.endswith(".gz") else open
        L = op(o.trace, "rt", errors="replace").read().splitlines()
        tr = kev.parse(L)
        r = ipc.reconstruct(L, tr.cps)
        r["transactions"] = r["transactions"][:200]
        _out(r)
        return 0
    if c == "contract":
        p = _p("contract")
        p.add_argument("op", choices=["show", "check", "policy", "compare"])
        p.add_argument("--contract")
        p.add_argument("--trace")
        p.add_argument("--policy")
        o = p.parse_args(rest)
        con = json.load(open(o.contract)) if o.contract else vehicle.contract()
        if o.op == "show":
            _out(con)
        elif o.op == "policy":
            sys.stdout.write(ctr.generate_policy(con))
        elif o.op == "compare":
            r = ctr.compare_policy(con, open(o.policy).read())
            _out({k: v for k, v in r.items() if k != "policy"})
            return {"PASS": 0, "FAIL": 1}.get(r["verdict"], 2)
        else:
            op = gzip.open if (o.trace or "").endswith(".gz") else open
            L = op(o.trace, "rt", errors="replace").read().splitlines()
            tr = kev.parse(L)
            obs = ctr.observed_from_ipc(ipc.reconstruct(L, tr.cps), tr.names)
            r = ctr.check(con, obs)
            _out(r)
            return {"PASS": 0, "FAIL": 1}.get(r["verdict"], 2)
        return 0
    if c == "sched":
        p = _p("sched")
        p.add_argument("--fault", choices=["fusion_overrun", "cpu_hog"])
        p.add_argument("--autopilot", action="store_true")
        p.add_argument("--budget", type=int, default=60)
        o = p.parse_args(rest)
        cfg = vehicle.sched_config(o.fault)
        if o.autopilot:
            r = schedmodel.autopilot(cfg, ["arbiter", "fusion", "estimator", "advisor_ai"],
                                     keep_above=[("arbiter", "advisor_ai"), ("fusion", "advisor_ai"), ("estimator", "advisor_ai")], budget=o.budget)
            r.pop("config")
            _out(r)
            return 0
        r = schedmodel.simulate(cfg, keep_trace=False)
        _out({"kpi": r["kpi"], "audit": schedmodel.audit(r)})
        return 0
    if c == "faults":
        p = _p("faults")
        p.add_argument("spec", nargs="?", help="JSON file: list of {fault,target?,expect?}; default: built-in vehicle campaign")
        o = p.parse_args(rest)
        spec = json.load(open(o.spec)) if o.spec else [
            {"fault": "fusion_overrun", "expect": "detect"}, {"fault": "cpu_hog", "expect": "detect"},
            {"fault": "server_stall", "target": "planner_srv", "expect": "detect"},
            {"fault": "process_crash", "target": "advisor_ai", "expect": "tolerate"}]
        r = faults.run_campaign(spec)
        _out(r)
        return 0 if r["verdict"] == "PASS" else 1
    if c == "check-supervisor":
        p = _p("check-supervisor")
        p.add_argument("--depth", type=int, default=4)
        o = p.parse_args(rest)
        r = faults.check_supervisor(o.depth)
        _out(r)
        return 0 if r["verdict"] == "PASS" else 1
    if c == "prov":
        p = _p("prov")
        p.add_argument("artifacts", nargs="*")
        p.add_argument("--platform", default="unspecified")
        p.add_argument("--spdx", action="store_true")
        p.add_argument("--verify")
        o = p.parse_args(rest)
        if o.verify:
            bad = provenance.verify_manifest(str(ROOT), json.load(open(o.verify)))
            _out({"ok": not bad, "problems": bad})
            return 1 if bad else 0
        m = provenance.manifest(str(ROOT), o.artifacts, {"platform": o.platform})
        _out(provenance.spdx(m) if o.spdx else m)
        return 0
    raise SystemExit(f"unknown command {c}")
