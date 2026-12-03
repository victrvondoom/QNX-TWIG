"""Experiment memory: what every device has already proved, kept as a small
knowledge graph so planners and rollouts don't re-learn it.

Four operations (remember, recall, improve, forget) over one JSON file
($TWIG_MEMORY, default ~/.twig/memory.json). Every fact cites the event-log
ledger head it came from, so a fact can be traced back to verified evidence."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402

from . import ledger  # noqa: E402

DEFAULT = os.path.join(os.path.expanduser("~"), ".twig", "memory.json")
DECIDED = {"SHIP_TREATMENT", "KEEP_CONTROL", "REJECT_TREATMENT_GUARDRAIL"}


def _evidence(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    v = ledger.verify(lines) if any('"h":"' in ln for ln in lines) else {"ok": None}
    digest = hashlib.sha256("".join(lines).encode()).hexdigest()
    return {"file_sha256": digest, "ledger_ok": v.get("ok"), "ledger_head": v.get("head")}


class Memory:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("TWIG_MEMORY") or DEFAULT
        try:
            with open(self.path, encoding="utf-8") as f:
                self.facts: list[dict] = json.load(f)["facts"]
        except FileNotFoundError:
            self.facts = []

    def save(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "facts": self.facts}, f, indent=1)
        os.replace(tmp, self.path)

    # --------------------------------------------------------- remember ----
    def remember(self, events: str, device: str, now: float | None = None) -> list[dict]:
        ev = _evidence(events)
        if ev["ledger_ok"] is False:
            raise ValueError(f"{events}: hash chain broken; refusing to learn from tampered evidence")
        have = {f["id"] for f in self.facts}
        new = []
        for r in ta.summarise(events)["experiments"]:
            fid = hashlib.sha256(f"{device}|{r['id']}|{ev['file_sha256']}".encode()).hexdigest()[:16]
            if fid in have:
                continue
            m, lat = r.get("metric") or {}, r.get("latency_p99") or {}
            fact = {"id": fid, "t": now or time.time(), "device": device, "exp": r["id"], "key": r["key"],
                    "control": r["control"], "treatment": r["treatment"],
                    "control_name": r["control_name"], "treatment_name": r["treatment_name"],
                    "verdict": r["verdict"], "pairs": r["pairs"], "trips": r["trips"],
                    "delta": m.get("delta"), "p": m.get("p"),
                    "p99_control_ns": lat.get("control_ns"), "p99_treatment_ns": lat.get("treatment_ns"),
                    "evidence": ev, "superseded_by": None}
            self.facts.append(fact)
            new.append(fact)
        return new

    # ----------------------------------------------------------- recall ----
    def recall(self, key: str | None = None, device: str | None = None,
               treatment=None, include_superseded: bool = False) -> list[dict]:
        out = [f for f in self.facts
               if (key is None or f["key"] == key) and (device is None or f["device"] == device)
               and (treatment is None or treatment in (f["treatment"], f["treatment_name"]))
               and (include_superseded or not f["superseded_by"])]
        return sorted(out, key=lambda f: -f["t"])

    def decision(self, key: str, treatment) -> dict:
        """Fleet-level view of one change: may it be rolled out?"""
        facts = [f for f in self.recall(key, treatment=treatment) if f["verdict"] in DECIDED]
        by = {v: sum(1 for f in facts if f["verdict"] == v) for v in DECIDED}
        if by["REJECT_TREATMENT_GUARDRAIL"]:
            state = "BLOCKED"          # a guardrail trip anywhere vetoes rollout
        elif by["SHIP_TREATMENT"] and not by["KEEP_CONTROL"]:
            state = "PROVEN"
        elif by["SHIP_TREATMENT"]:
            state = "CONFLICTING"
        else:
            state = "UNPROVEN"
        return {"key": key, "treatment": treatment, "state": state, "counts": by,
                "devices": sorted({f["device"] for f in facts}), "facts": [f["id"] for f in facts]}

    # ---------------------------------------------------------- improve ----
    def improve(self) -> dict:
        """Supersede stale facts (same device, flag and arms: newest wins) and
        report fleet conflicts (different decided verdicts on different devices)."""
        latest: dict[tuple, dict] = {}
        superseded = 0
        for f in sorted(self.facts, key=lambda x: x["t"]):
            k = (f["device"], f["key"], f["control"], f["treatment"])
            if k in latest and not latest[k]["superseded_by"]:
                latest[k]["superseded_by"] = f["id"]
                superseded += 1
            latest[k] = f
        conflicts = []
        pairs = {(f["key"], f["control"], f["treatment"]) for f in self.facts}
        for key, c, t in sorted(pairs, key=str):
            vs = {f["device"]: f["verdict"] for f in self.recall(key) if f["control"] == c
                  and f["treatment"] == t and f["verdict"] in DECIDED}
            if len(set(vs.values())) > 1:
                conflicts.append({"key": key, "control": c, "treatment": t, "verdicts": vs})
        return {"superseded": superseded, "conflicts": conflicts}

    # ----------------------------------------------------------- forget ----
    def forget(self, fact: str | None = None, key: str | None = None, device: str | None = None) -> int:
        if not (fact or key or device):
            raise ValueError("forget needs a fact id, --key or --device")
        keep = [f for f in self.facts if not ((fact is None or f["id"] == fact) and
                                              (key is None or f["key"] == key) and
                                              (device is None or f["device"] == device))]
        n = len(self.facts) - len(keep)
        gone = {f["id"] for f in self.facts} - {f["id"] for f in keep}
        for f in keep:
            if f["superseded_by"] in gone:
                f["superseded_by"] = None
        self.facts = keep
        return n

    # ------------------------------------------------------------ graph ----
    def graph(self) -> dict:
        nodes, edges = {}, []
        for f in self.recall():
            d, x = f"device:{f['device']}", f"exp:{f['device']}/{f['exp']}"
            fl, t = f"flag:{f['key']}", f"variant:{f['key']}={f['treatment_name']}"
            for n, kind in ((d, "device"), (x, "experiment"), (fl, "flag"), (t, "variant")):
                nodes[n] = kind
            edges += [(d, "ran", x), (x, "tested", t), (t, "of", fl), (x, f["verdict"].lower(), t)]
        return {"nodes": [{"id": k, "kind": v} for k, v in nodes.items()],
                "edges": [{"from": a, "rel": r, "to": b} for a, r, b in edges]}

    def context(self, key: str | None = None, limit: int = 8) -> str:
        def _p(p):   # never "p 0": a floor, an estimate, or unknown
            return "n/a" if not isinstance(p, (int, float)) else "< 1e-300" if p <= 1e-300 else f"{p:.3g}"

        """Plain-text summary for an LLM prompt."""
        rows = self.recall(key)[:limit]
        return "\n".join(f"- {f['device']}: {f['key']} {f['control_name']}->{f['treatment_name']} "
                         f"= {f['verdict']} (pairs {f['pairs']}, delta {f['delta']}, p {_p(f['p'])})"
                         for f in rows) or "(no prior experiments)"
