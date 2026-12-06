"""Architecture contract: intended process graph vs what was observed. Deterministic, fail-closed.

Contract (JSON):
  {"name", "processes": [{"name","role":"critical|advisory|infra","prio","policy"}],
   "ipc": [{"from","to","reply_budget_us"?}],           # the ONLY allowed client->server edges
   "isolation": [{"from_role","to_role"}],              # always denied, even if listed in ipc
   "safe_state": {"owner": <process>, "action": str}}   # required for any contract with advisory processes
Observations: {"processes": [{"name","pid"?,"prio"?,"policy"?}], "edges": [{"from","to","max_latency_us"?,"n"?}]}
Verdicts: PASS | FAIL | INCONCLUSIVE (nothing observed). Never PASS on missing evidence.
"""
from __future__ import annotations
import re

ROLES = ("critical", "advisory", "infra")


def validate_contract(c: dict) -> list[str]:
    e = []
    names = [p.get("name") for p in c.get("processes", [])]
    if not names:
        e.append("no processes")
    if len(set(names)) != len(names):
        e.append("duplicate process names")
    for p in c.get("processes", []):
        if p.get("role") not in ROLES:
            e.append(f"{p.get('name')}: role must be one of {ROLES}")
    for x in c.get("ipc", []):
        for k in ("from", "to"):
            if x.get(k) not in names:
                e.append(f"ipc edge references unknown process {x.get(k)!r}")
    if any(p.get("role") == "advisory" for p in c.get("processes", [])) and not c.get("safe_state", {}).get("owner"):
        e.append("contract has advisory processes but no safe_state.owner")
    return e


def check(contract: dict, obs: dict) -> dict:
    errs = validate_contract(contract)
    if errs:
        return {"verdict": "FAIL", "findings": [{"rule": "CONTRACT_INVALID", "severity": "error", "detail": x} for x in errs]}
    role = {p["name"]: p["role"] for p in contract["processes"]}
    spec = {p["name"]: p for p in contract["processes"]}
    allowed = {(x["from"], x["to"]): x for x in contract.get("ipc", [])}
    denied = {(x["from_role"], x["to_role"]) for x in contract.get("isolation", [])}
    f = []
    seen = {p["name"]: p for p in obs.get("processes", [])}
    if not seen and not obs.get("edges"):
        return {"verdict": "INCONCLUSIVE", "findings": [], "reason": "no observations to check"}

    def add(rule, sev, detail, **kw):
        f.append({"rule": rule, "severity": sev, "detail": detail, **kw})

    for n in spec:
        if obs.get("processes") and n not in seen:
            add("PROCESS_MISSING", "error", f"{n} is in the contract but was not observed")
    for n, p in seen.items():
        if n not in spec:
            add("PROCESS_UNDECLARED", "error", f"{n} observed but not declared", process=n)
            continue
        want = spec[n]
        if want.get("prio") is not None and p.get("prio") is not None and p["prio"] != want["prio"]:
            add("PRIORITY_MISMATCH", "error", f"{n}: priority {p['prio']}, contract {want['prio']}", process=n)
        if want.get("policy") and p.get("policy") and p["policy"] != want["policy"]:
            add("POLICY_MISMATCH", "error", f"{n}: policy {p['policy']}, contract {want['policy']}", process=n)
    crit = [spec[n] for n in spec if role[n] == "critical" and spec[n].get("prio") is not None]
    for a in (spec[n] for n in spec if role[n] == "advisory" and spec[n].get("prio") is not None):
        for c in crit:
            if a["prio"] >= c["prio"]:
                add("ADVISORY_OUTRANKS_CRITICAL", "error", f"advisory {a['name']} (prio {a['prio']}) >= critical {c['name']} ({c['prio']})")
    for e in obs.get("edges", []):
        k = (e["from"], e["to"])
        if k[0] not in role or k[1] not in role:
            add("EDGE_UNDECLARED_PROCESS", "error", f"{k[0]} -> {k[1]} involves an undeclared process", edge=k)
            continue
        if (role[k[0]], role[k[1]]) in denied:
            add("ISOLATION_VIOLATION", "error", f"{k[0]} ({role[k[0]]}) -> {k[1]} ({role[k[1]]}) is forbidden", edge=k)
        elif k not in allowed:
            add("UNAUTHORISED_IPC", "error", f"{k[0]} -> {k[1]} is not in the contract", edge=k)
        else:
            b = allowed[k].get("reply_budget_us")
            if b is not None and e.get("max_latency_us") is not None and e["max_latency_us"] > b:
                add("REPLY_BUDGET_EXCEEDED", "error", f"{k[0]} -> {k[1]}: {e['max_latency_us']:.0f} us > {b} us", edge=k)
    return {"verdict": "FAIL" if any(x["severity"] == "error" for x in f) else "PASS", "findings": f}


# ------------------------------------------------------------------ secpol --
# Subset parser. Recognised: comments, `type NAME;`, `allow SRC DST:CLASS { perm ... };` (or a single perm).
# Everything else is returned in `unsupported` and makes any comparison INCONCLUSIVE (fail closed).
_TYPE = re.compile(r"^type\s+(\w+)\s*;$")
_ALLOW = re.compile(r"^allow\s+(\w+)\s+(\w+|self)\s*:\s*(\w+)\s*(?:\{([^}]*)\}|(\w+))\s*;$")


def parse_policy(text: str) -> dict:
    types, rules, unsupported = set(), [], []
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    for ln, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].split("//", 1)[0].strip()
        if not line:
            continue
        if m := _TYPE.match(line):
            types.add(m.group(1))
        elif m := _ALLOW.match(line):
            perms = (m.group(4) or m.group(5)).split()
            rules.append({"src": m.group(1), "dst": m.group(2), "class": m.group(3), "perms": sorted(perms), "line": ln})
        else:
            unsupported.append({"line": ln, "text": raw.strip()})
    return {"types": sorted(types), "rules": rules, "unsupported": unsupported}


def generate_policy(contract: dict) -> str:
    """DRAFT policy fragment from the contract's allowed IPC. Not validated against secpolcompile here."""
    out = ["# DRAFT generated from architecture contract %r" % contract.get("name", ""),
           "# REVIEW REQUIRED: validate with the QNX secpolcompile tool on a build host before use.", ""]
    for p in contract["processes"]:
        out.append(f"type {p['name']}_t;")
    out.append("")
    for x in contract.get("ipc", []):
        out.append(f"allow {x['from']}_t {x['to']}_t:channel {{ connect }};")
    return "\n".join(out) + "\n"


def compare_policy(contract: dict, policy_text: str) -> dict:
    pol = parse_policy(policy_text)
    f = []
    if pol["unsupported"]:
        f.append({"rule": "POLICY_UNSUPPORTED_SYNTAX", "severity": "error",
                  "detail": f"{len(pol['unsupported'])} statement(s) not understood; refusing to call this policy compliant",
                  "lines": [u["line"] for u in pol["unsupported"]]})
        return {"verdict": "INCONCLUSIVE", "findings": f, "policy": pol}
    want = {(x["from"] + "_t", x["to"] + "_t") for x in contract.get("ipc", [])}
    have = {(r["src"], r["dst"]) for r in pol["rules"] if r["class"] == "channel"}
    for a, b in sorted(have - want):
        f.append({"rule": "POLICY_EXTRA_ALLOW", "severity": "error", "detail": f"policy allows {a} -> {b}, contract does not"})
    for a, b in sorted(want - have):
        f.append({"rule": "POLICY_MISSING_ALLOW", "severity": "warning", "detail": f"contract needs {a} -> {b}, policy lacks it"})
    return {"verdict": "FAIL" if any(x["severity"] == "error" for x in f) else "PASS", "findings": f, "policy": pol}


def observed_from_ipc(rec: dict, names: dict) -> dict:
    """Map ipc.reconstruct() output (pids) to contract names. Unknown pids stay as pid:N so they fail loudly."""
    nm = lambda p: names.get(p, f"pid:{p}")
    edges = [{"from": nm(e["client_pid"]), "to": nm(e["server_pid"]), "n": e["n"],
              "max_latency_us": e["max_latency"] / 1000 if rec["unit"] == "ns" else None} for e in rec["edges"]]
    return {"processes": [{"name": n} for n in sorted(set(names.values()))], "edges": edges}
