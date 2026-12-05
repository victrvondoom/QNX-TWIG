"""TWIG experiment capsules: portable, evidence-carrying experiment knowledge.

A capsule packages one experiment from a twigd ledger so that another
engineer can understand it, check it, compare it with their own work and
decide whether to reproduce it. Three properties make it more than a report:

1. Selective disclosure of the on-target hash chain.
   twigd writes every event as PREFIX,"h":"<hex>"} with
   h_i = SHA-256(h_{i-1} || PREFIX_i), starting from 64 zeros (ledger.py).
   A capsule discloses only the lines that matter: the chain root, twigd_start,
   the application's registration, and the experiment's own events. Each run
   of undisclosed lines becomes {"elided": n, "h": h_last}. Starting from the
   root, the recipient recomputes the chain: every disclosed line must hash
   correctly from its predecessor, the seq numbers must count the elided lines
   exactly, and the chain must end at the declared head. Under SHA-256 collision
   resistance this binds every disclosed event, in order, to that head. Raw
   telemetry (per-window events) is not disclosed unless the publisher asks for it.

2. Facts that matter come from the chain, not from the publisher.
   The platform (qnx, linux-sim, or the Python test double), the twigd
   version, the guardrail configuration and the workload's period, budget and
   priority are read from the disclosed ledger lines. Publisher-declared
   fields (QNX release, architecture, QEMU or board, commit) are kept apart
   and labelled "declared". A capsule whose declarations contradict its chain
   is refused, so a simulation cannot be relabelled as QNX evidence.

3. Re-derivation.
   The verdict, the p-values and the latency aggregates are recomputed from
   the disclosed block events with the same analyser (twig_analyze). If the
   publisher's numbers disagree with the recomputation, the capsule is refused.

What none of this proves: that the publisher ran what they say on the
hardware they say, or that the chain head is the one their twigd really
produced. Integrity (the digest) and consistency (the chain) are not
authenticity. Authenticity signals come only from outside the capsule (for
example, the account a gist transport reports), and the only way to trust a
result on your system is to reproduce it there.

Capsules are JSON data only: they are parsed with json.loads, never
evaluated, unpickled or imported, and no field is ever executed.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import math
import os
import re
import socket
import sys
import tempfile
import time

from . import ledger, schema
from .security import injection_flags, redact

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402

SCHEMA = "twig-experiment-capsule"
VERSION = 2          # v2 adds the optional publisher.location; a capsule without one is still written as v1
MAX_BYTES = 2 * 1024 * 1024          # a capsule is a document, not a telemetry dump
MAX_DEPTH = 24
ANALYSER = "twig_analyze/1"
CANONICAL = "json: sorted keys, separators (',', ':'), UTF-8, ensure_ascii=false; " \
            "digest over the capsule without 'capsule_id' and 'integrity'"
ID_RE = re.compile(r"^tc1-[0-9a-f]{24}$")
H_RE = re.compile(r"^[0-9a-f]{64}$")

# platform label in twigd's own ledger -> execution source
SOURCES = {"qnx": "qnx_target", "linux-sim": "linux_sim"}
SOURCE_TEXT = {
    "qnx_target": "measured on QNX (twigd built for QNX says so in its ledger)",
    "linux_sim": "SIMULATION: the Linux emulation of QNX IPC (target/sim), not QNX",
    "host_test_double": "SIMULATION: the Python test double (twig/sim.py), nothing was measured",
    "declared_only": "publisher-reported only: no ledger evidence was disclosed",
    "unknown": "unknown platform: the ledger does not say",
}
# fields a capsule must never carry: trust is decided by each recipient, locally
RECIPIENT_ONLY = {"trust", "state", "verified", "is_verified", "locally_reproduced", "locally_validated",
                  "reproduced", "approved", "permissions", "grant", "policy"}
# event kinds disclosed for an experiment (window events are raw telemetry: opt-in)
EXP_EVENTS = {"exp_start", "block_start", "block", "exp_end", "admission", "abort"}
APP_EVENTS = {"rollback", "rollback_applied", "tail", "baseline_breach", "drop", "torn"}
FLAG_EVENTS = {"set", "clear"}


class CapsuleError(ValueError):
    """A capsule (or the evidence for one) is invalid. `reasons` lists every problem found."""

    def __init__(self, reasons: list[str] | str):
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


# ------------------------------------------------------------------ digest --
def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest_of(c: dict) -> str:
    return hashlib.sha256(canonical({k: v for k, v in c.items() if k not in ("capsule_id", "integrity")})).hexdigest()


def seal(c: dict) -> dict:
    d = digest_of(c)
    c["capsule_id"] = "tc1-" + d[:24]
    c["integrity"] = {"alg": "sha256", "canonical": CANONICAL, "digest": d}
    return c


def dumps_pretty(c: dict) -> str:
    return json.dumps(c, indent=1, ensure_ascii=False, sort_keys=False) + "\n"


# ----------------------------------------------------------------- privacy --
_COMMON = {"root", "user", "admin", "pi", "qnx", "vm", "localhost", "twig", "host", "test", "ubuntu"}
PRIVACY_RULES = [
    ("secret", None),   # security.redact: tokens, keys, env secrets
    ("user@host", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)*\b")),
    ("ip", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:[0-9a-fA-F]{1,4}:){3,7}[0-9a-fA-F]{1,4}\b")),
    ("path", re.compile(r"(?<![\w.])(?:[A-Za-z]:\\|~/|/)(?:[\w.@+-]+[/\\])+[\w.@+-]*")),
    ("hostname", re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:local|lan|internal|corp|home|localdomain|intranet)\b", re.I)),
]


def _local_names() -> list[tuple[str, str]]:
    out = []
    for kind, fn in (("hostname", socket.gethostname), ("user", getpass.getuser)):
        try:
            v = (fn() or "").split(".")[0]
        except Exception:  # noqa: BLE001 - no name, nothing to redact
            continue
        if len(v) >= 3 and v.lower() not in _COMMON:
            out.append((kind, v))
    return out


def scrub(text: str, field: str, removed: list[dict]) -> str:
    """Remove secrets, user@host, IPs, local paths, hostnames and the local
    user/host name from free text, recording what was removed (kind only)."""
    if not isinstance(text, str) or not text:
        return text
    out = redact(text)
    if out != text:
        removed.append({"field": field, "kind": "secret"})
    for kind, rx in PRIVACY_RULES[1:]:
        new = rx.sub(f"[{kind}]", out)
        if new != out:
            removed.append({"field": field, "kind": kind})
        out = new
    for kind, name in _local_names():
        new = re.sub(rf"(?i)\b{re.escape(name)}\b", f"[{kind}]", out)
        if new != out:
            removed.append({"field": field, "kind": kind})
        out = new
    return out


def sensitive(text: str) -> list[str]:
    """Kinds of sensitive-looking content in a string (for ledger lines, which cannot be edited)."""
    kinds = []
    if redact(text) != text:
        kinds.append("secret")
    for kind, rx in PRIVACY_RULES[1:]:
        if rx.search(text):
            kinds.append(kind)
    for kind, name in _local_names():
        if re.search(rf"(?i)\b{re.escape(name)}\b", text):
            kinds.append(kind)
    return kinds


# ------------------------------------------------------------ chain slices --
def _split(line: str) -> tuple[str, str, dict]:
    line = line.rstrip("\n")
    if len(line) < ledger.SUFFIX_LEN or line[-ledger.SUFFIX_LEN:-66] != ',"h":"' or not line.endswith('"}'):
        raise CapsuleError("ledger line without a valid h field")
    try:
        obj = json.loads(line)
    except ValueError:
        raise CapsuleError("ledger line is not JSON") from None
    if not isinstance(obj, dict):
        raise CapsuleError("ledger line is not a JSON object")
    return line[:-ledger.SUFFIX_LEN], line[-66:-2], obj


def verify_slice(chain: dict) -> dict:
    """Recompute a disclosed chain slice. Returns {ok, lines, head, length,
    root_h, seq_checked} or raises CapsuleError with the first problem."""
    if not isinstance(chain, dict):
        raise CapsuleError("evidence.chain must be an object")
    entries = chain.get("entries")
    if not isinstance(entries, list) or not entries:
        raise CapsuleError("evidence.chain.entries is empty")
    prev, pos, lines, root_h, seq_checked = ledger.ZERO, 0, [], None, True
    index: list[tuple[int, str]] = []
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or len(e) not in (1, 2):
            raise CapsuleError(f"chain entry {i}: malformed")
        if "line" in e:
            if not isinstance(e["line"], str) or len(e["line"]) > 8192:
                raise CapsuleError(f"chain entry {i}: line must be a string of at most 8192 characters")
            prefix, h, obj = _split(e["line"])
            if pos == 0 and obj.get("ev") != "ledger":
                raise CapsuleError("chain must start at its root (a 'ledger' line)")
            if pos > 0 and obj.get("ev") == "ledger":
                raise CapsuleError(f"chain entry {i}: a second root inside one slice")
            if "seq" in obj:
                if obj["seq"] != pos:
                    raise CapsuleError(f"chain entry {i}: seq {obj['seq']} but {pos} events precede it "
                                       "(elided counts do not match)")
            else:
                seq_checked = False
            if hashlib.sha256((prev + prefix).encode()).hexdigest() != h:
                raise CapsuleError(f"chain entry {i}: hash mismatch (line edited, reordered or not on this chain)")
            if pos == 0:
                root_h = h
            prev, pos = h, pos + 1
            lines.append(e["line"])
            index.append((pos - 1, h))
        elif "elided" in e:
            n, h = e.get("elided"), e.get("h")
            if pos == 0:
                raise CapsuleError("chain root may not be elided")
            if not isinstance(n, int) or isinstance(n, bool) or n < 1 or not isinstance(h, str) or not H_RE.match(h):
                raise CapsuleError(f"chain entry {i}: elided entry needs a count >= 1 and a 64-hex h")
            prev, pos = h, pos + n
        else:
            raise CapsuleError(f"chain entry {i}: needs 'line' or 'elided'")
    if chain.get("head") != prev:
        raise CapsuleError("chain does not end at the declared head")
    if chain.get("length") != pos:
        raise CapsuleError(f"chain length {chain.get('length')} declared, {pos} counted")
    return {"ok": True, "lines": lines, "head": prev, "length": pos, "root_h": root_h, "seq_checked": seq_checked,
            "index": index}


def _chains(lines: list[str]) -> list[tuple[int, int]]:
    """[start, end) index ranges of each chain (a twigd start begins a new one)."""
    starts = [i for i, ln in enumerate(lines) if '"ev":"ledger"' in ln[:120]]
    if not starts or starts[0] != 0:
        raise CapsuleError("events file does not start with a ledger root")
    return [(s, starts[k + 1] if k + 1 < len(starts) else len(lines)) for k, s in enumerate(starts)]


def build_slice(lines: list[str], keep: set[int], start: int, end: int) -> dict:
    """Disclose lines[i] for i in keep (within [start, end)); elide the rest."""
    entries, run, run_h = [], 0, None
    for i in range(start, end):
        if i == start or i in keep:
            if run:
                entries.append({"elided": run, "h": run_h})
                run = 0
            entries.append({"line": lines[i].rstrip("\n")})
        else:
            run += 1
            run_h = _split(lines[i])[1]
    if run:
        entries.append({"elided": run, "h": run_h})
    head = _split(lines[end - 1])[1]
    return {"alg": "sha256-chain", "rule": "h_i = SHA-256(h_{i-1} || prefix_i), h_-1 = 64 zeros",
            "entries": entries, "head": head, "length": end - start}


# ---------------------------------------------------------------- derive ----
def _classify(root: dict, start: dict | None) -> str:
    p = (start or {}).get("platform") or root.get("platform")
    if p in SOURCES:
        return SOURCES[p]
    if (start or {}).get("version") == "sim":
        return "host_test_double"
    return "unknown"


def _median(xs):
    xs = sorted(x for x in xs if isinstance(x, (int, float)))
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def derive(lines: list[str], exp_id: str) -> dict:
    """Everything a capsule says about an experiment that can be recomputed
    from ledger lines: environment, workload, guardrail, spec, measurements,
    statistics. Used by the builder and, on the disclosed lines only, by the importer."""
    objs = [json.loads(ln) for ln in lines]
    root = objs[0] if objs and objs[0].get("ev") == "ledger" else {}
    tstart = next((o for o in objs if o.get("ev") == "twigd_start"), None)
    starts = [i for i, o in enumerate(objs) if o.get("ev") == "exp_start" and o.get("id") == exp_id]
    if not starts:
        raise CapsuleError(f"experiment {exp_id!r} not found in the evidence")
    s = starts[-1]
    spec = objs[s]
    end = next((o for o in objs[s:] if o.get("ev") == "exp_end" and o.get("id") == exp_id), None)
    blocks = [o for o in objs[s:] if o.get("ev") == "block" and o.get("id") == exp_id]
    t0 = spec.get("t", 0)
    t1 = (end or {}).get("t", objs[-1].get("t", t0)) + 2_000_000_000
    clients = [o for o in objs[:s] if o.get("ev") == "client"]
    up = {}
    for c in clients:
        if c.get("state") == "up" or "state" not in c:
            up[c.get("app")] = c
        elif c.get("state") in ("down", "gone", "exit"):
            up.pop(c.get("app"), None)
    rb = [o for o in objs[s:] if o.get("ev") == "rollback" and t0 <= o.get("t", t0) <= t1]
    apps = {o.get("app") for o in rb} or {a for a in up if a != "twigbench"} or set(up)
    app = sorted(a for a in apps if a)[0] if apps - {None} else None
    client = up.get(app)
    applied = [o for o in objs[s:] if o.get("ev") == "rollback_applied" and o.get("app") == app and t0 <= o.get("t", t0) <= t1]

    # the analyser, on exactly these lines
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write("\n".join(ln.rstrip("\n") for ln in lines[: (objs.index(end) + 1 if end else len(lines))]) + "\n")
        tmp = f.name
    try:
        res = next((r for r in ta.summarise(tmp)["experiments"] if r["id"] == exp_id), None)
    finally:
        os.unlink(tmp)
    if res is None:
        raise CapsuleError(f"the analyser found no experiment {exp_id!r}")

    def arm(a):
        bs = [b for b in blocks if b.get("arm") == a]
        if not bs:
            return None
        cyc = sum(b.get("cycles", 0) for b in bs)
        mn = sum(b.get("metric_mean", 0) * b.get("metric_n", 0) for b in bs)
        mnn = sum(b.get("metric_n", 0) for b in bs)
        return {"blocks": len(bs), "cycles": cyc, "deadline_misses": sum(b.get("misses", 0) for b in bs),
                "p50_us_median_block": _us(_median([b.get("p50_ns") for b in bs])),
                "p99_us_median_block": _us(_median([b.get("p99_ns") for b in bs])),
                "p99_us_worst_block": _us(max(b.get("p99_ns", 0) for b in bs)),
                "max_us": _us(max(b.get("max_ns", 0) for b in bs)),
                "metric_mean": round(mn / mnn, 9) if mnn else None}
    budget_us = _us((client or {}).get("budget_ns"))
    arms = {"control": arm("C"), "treatment": arm("T")}
    worst = max([x["p99_us_worst_block"] for x in arms.values() if x and x["p99_us_worst_block"] is not None] or [0])
    return {
        "source": {"platform": (tstart or {}).get("platform") or root.get("platform"),
                   "classification": _classify(root, tstart), "twigd_version": (tstart or {}).get("version"),
                   "proto": (tstart or {}).get("proto"), "cycles_per_sec": (tstart or {}).get("cycles_per_sec")},
        "guardrail": {k: (tstart or {}).get(k) for k in ("guard_misses", "warmup_guard", "miss_budget", "tail_risk_ppm",
                                                         "tail_min_windows", "tail_k_milli", "tick_ms")},
        "workload": {"application": app, "priority": (client or {}).get("prio"),
                     "period_us": _us((client or {}).get("period_ns")), "budget_us": budget_us,
                     "window_cycles": (client or {}).get("window_cycles")},
        "experiment": {"id": exp_id, "flag": spec.get("key"), "control": spec.get("control_name", spec.get("control")),
                       "treatment": spec.get("treatment_name", spec.get("treatment")),
                       "control_value": spec.get("control"), "treatment_value": spec.get("treatment"),
                       "blocks": spec.get("blocks"), "block_ms": spec.get("block_ms"),
                       "washout_cycles": spec.get("washout_cycles"), "guard_misses": spec.get("guard_misses"),
                       "seed": spec.get("seed"), "schedule": spec.get("schedule"),
                       "state": (end or {}).get("state", "unfinished"), "end_reason": (end or {}).get("reason"),
                       "trips": (end or {}).get("trips", 0)},
        "measurements": {
            "basis": "per-arm aggregates of twigd block events (washout excluded by twigd); latency is per-cycle "
                     "execution time measured on the target",
            "sample_count": sum(x["cycles"] for x in arms.values() if x),
            "arms": arms,
            "deadline_misses": sum(x["deadline_misses"] for x in arms.values() if x),
            "worst_p99_budget_ratio": round(worst / budget_us, 4) if budget_us else None,
            "rollbacks": [{"key": o.get("key"), "from": o.get("from"), "to": o.get("to"), "mode": o.get("mode"),
                           "window_misses": o.get("window_misses"), "handler_prio": o.get("handler_prio")} for o in rb],
            "rollback_latency_us": [o.get("latency_us") for o in applied],
        },
        "statistical_result": {
            "verdict": res["verdict"], "pairs": res.get("pairs"), "state": res.get("state"), "trips": res.get("trips"),
            "metric": res.get("metric"), "latency_p99": res.get("latency_p99"),
            "method": "paired switchback blocks: paired t-test and always-valid mSPRT p on per-pair metric "
                      "differences; p99 latency non-inferiority (margin 10 %)",
            "alpha": ta.ALPHA, "analyser": ANALYSER,
        },
    }


def _us(ns):
    return round(ns / 1000, 3) if isinstance(ns, (int, float)) else None


def _disclose(lines: list[str], start: int, end: int, exp_id: str, include_raw: bool) -> tuple[set[int], int]:
    objs = {i: json.loads(lines[i]) for i in range(start, end)}
    s = max((i for i, o in objs.items() if o.get("ev") == "exp_start" and o.get("id") == exp_id), default=None)
    if s is None:
        raise CapsuleError(f"experiment {exp_id!r} not found")
    e = next((i for i in range(s, end) if objs[i].get("ev") == "exp_end" and objs[i].get("id") == exp_id), end - 1)
    t0, t1 = objs[s].get("t", 0), objs[e].get("t", 0) + 2_000_000_000
    keep = {start}
    keep |= {i for i, o in objs.items() if o.get("ev") == "twigd_start"}
    keep |= {i for i, o in objs.items() if i < s and o.get("ev") == "client"}
    keep |= {i for i, o in objs.items() if i < s and o.get("ev") == "admission" and o.get("id") == exp_id}
    for i in range(s, end):
        o = objs[i]
        ev, ts = o.get("ev"), o.get("t", 0)
        if ev in EXP_EVENTS and o.get("id") == exp_id:
            keep.add(i)
        elif i <= e and ev in FLAG_EVENTS:
            keep.add(i)
        elif ev in APP_EVENTS and t0 <= ts <= t1 and o.get("app") != "twigbench":
            keep.add(i)
        elif include_raw and ev == "window" and t0 <= ts <= objs[e].get("t", ts) and o.get("app") != "twigbench":
            keep.add(i)
    return keep, e


def _read_declared(evdir: str) -> tuple[dict, list[str], list[dict]]:
    """Publisher declarations from an evidence package (scripts/evidence.sh):
    provenance.txt and uname.txt. Only allow-listed fields are taken; the
    ssh target, the hostname and paths are never read into a capsule."""
    decl, excluded, hashes = {}, [], []
    p = os.path.join(evdir, "provenance.txt")
    if os.path.exists(p):
        kv = {}
        with open(p, encoding="utf-8", errors="replace") as f:
            for ln in f:
                k, _, v = ln.strip().partition("=")
                kv[k] = v
        if kv.get("git_commit") and re.fullmatch(r"[0-9a-f]{7,40}", kv["git_commit"]):
            decl["source_commit"] = kv["git_commit"]
        if kv.get("git_dirty_files", "").isdigit():
            decl["source_modified_files"] = int(kv["git_dirty_files"])
        if kv.get("arch") and re.fullmatch(r"[A-Za-z0-9_-]{1,24}", kv["arch"]):
            decl["architecture"] = kv["arch"]
        if kv.get("platform") in ("qnx", "linux-sim"):
            decl["platform"] = kv["platform"]
        if kv.get("compiler"):
            decl["compiler"] = kv["compiler"][:120]
        for k, v in kv.items():
            if k.startswith("sha256_") and re.fullmatch(r"[0-9a-f]{64}", v) and re.fullmatch(r"sha256_[a-z0-9_]{1,24}", k):
                hashes.append({"binary": k[7:], "sha256": v})
        if kv.get("target"):
            excluded.append("ssh target (provenance.txt 'target')")
        if kv.get("run_id"):
            excluded.append("run id")
    u = os.path.join(evdir, "uname.txt")
    if os.path.exists(u):
        with open(u, encoding="utf-8", errors="replace") as f:
            parts = f.read().split()
        if len(parts) >= 3:
            decl["os"] = f"{parts[0]} {parts[2]}"[:80]       # sysname release; nodename (parts[1]) is never taken
            if parts[0] == "QNX":
                decl["qnx_version"] = parts[2][:24]
            excluded.append("hostname (uname nodename)")
    return decl, excluded, hashes


def build(events_path: str, exp_id: str, *, title: str | None = None, publisher: str = "anonymous",
          description: str = "", environment: str | None = None, include_raw: bool = False,
          include_evidence: bool = True, now: float | None = None, declared: dict | None = None,
          location: dict | None = None) -> dict:
    """Build (and seal) a capsule from a twigd events.jsonl. Returns
    {"capsule": ..., "preview": ...}; nothing is stored or sent.

    `location` ({label, lat, lon}) is opt-in: the publisher's own statement of
    where they are, rounded to city precision (0.1 degree) and scrubbed. It is
    sealed with the rest, so it cannot change in transit, but it is never
    verified: recipients see it as declared."""
    st = os.stat(events_path)
    if st.st_size > 512 * 1024 * 1024:
        raise CapsuleError("events file larger than 512 MiB")
    with open(events_path, encoding="utf-8") as f:
        lines = [ln.rstrip("\n") for ln in f if ln.strip()]
    v = ledger.verify(lines)
    if not v["ok"]:
        raise CapsuleError(f"the events file fails its own hash chain at line {v.get('line')}: {v.get('error')}")
    file_sha = hashlib.sha256(("\n".join(lines) + "\n").encode()).hexdigest()
    span = None
    for a, b in _chains(lines):
        if any(f'"id":"{exp_id}"' in lines[i] and '"ev":"exp_start"' in lines[i] for i in range(a, b)):
            span = (a, b)
    if not span:
        raise CapsuleError(f"experiment {exp_id!r} not found in {os.path.basename(events_path)}")
    a, b = span
    keep, e = _disclose(lines, a, b, exp_id, include_raw)
    removed: list[dict] = []
    if location:
        from .geo import GeoError, place
        try:
            location = place(location, lambda t: scrub(t, "publisher.location", removed))
        except GeoError as e:
            raise CapsuleError(f"location: {e}") from None
    withheld = []
    for i in sorted(keep):
        if i != a and sensitive(lines[i]):
            withheld.append({"seq": i - a, "kinds": sensitive(lines[i])})
            keep.discard(i)
    chain_lines = [lines[i] for i in range(a, b) if i == a or i in keep]
    d = derive(chain_lines, exp_id)
    decl, excluded, hashes = _read_declared(os.path.dirname(os.path.abspath(events_path)))
    decl.update({k: v for k, v in (declared or {}).items() if v not in (None, "")})
    if environment:
        decl["execution_environment"] = environment
    elif "execution_environment" not in decl:
        decl["execution_environment"] = {"linux_sim": "linux-sim", "host_test_double": "test-double"}.get(
            d["source"]["classification"], "unknown")
    ex = d["experiment"]
    sr = d["statistical_result"]
    title = scrub(title or f"{ex['control']} versus {ex['treatment']} ({ex['flag']}) on {d['workload']['application']}",
                  "title", removed)
    c = {
        "schema": SCHEMA, "schema_version": 2 if location else 1,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now or time.time())),
        "title": title[:120],
        "summary": summary_text(d, decl),
        "publisher": {"pseudonym": scrub(publisher or "anonymous", "publisher", removed)[:40] or "anonymous",
                      "note": "a self-chosen name; not verified by TWIG",
                      **({"location": {**location, "note": "declared by the publisher, city precision; not verified"}}
                         if location else {})},
        "source": {**d["source"], "provenance": "ledger",
                   "declared": {k: (scrub(v, f"declared.{k}", removed) if isinstance(v, str) else v)
                                for k, v in decl.items()}},
        "workload": {**d["workload"], "provenance": "ledger",
                     "description": scrub(description, "workload.description", removed)[:300]},
        "guardrail": d["guardrail"],
        "experiment": ex,
        "measurements": d["measurements"],
        "statistical_result": sr,
        # Without disclosed evidence the recipient cannot check where it ran: the
        # source is then only what the publisher declares, and is never QNX evidence.
        "execution_status": {"source": d["source"]["classification"] if include_evidence else "declared_only",
                             "is_simulated": d["source"]["classification"] != "qnx_target" or not include_evidence,
                             "evidence_included": bool(include_evidence),
                             "meaning": SOURCE_TEXT[d["source"]["classification"] if include_evidence
                                                    else "declared_only"]},
        "evidence": {
            "chain": build_slice(lines, keep, a, b) if include_evidence else None,
            "events_file_sha256": file_sha,
            "binary_hashes": hashes,
            "note": "the chain binds every disclosed event to 'head'; it does not prove who produced the head",
        },
        "redaction": {"removed": removed, "excluded": excluded + ["ssh destinations, local paths and host names "
                                                                  "(never read)"],
                      "withheld_ledger_lines": withheld, "raw_telemetry_included": bool(include_raw and include_evidence),
                      "disclosed_lines": len(chain_lines) if include_evidence else 0,
                      "ledger_lines_total": b - a},
    }
    if decl.get("platform") and SOURCES.get(decl["platform"]) != d["source"]["classification"]:
        raise CapsuleError(f"provenance.txt says platform={decl['platform']} but the ledger says "
                           f"{d['source']['platform']}: refusing to package contradictory evidence")
    seal(c)
    return {"capsule": c, "preview": preview(c)}


def summary_text(d: dict, decl: dict) -> str:
    ex, w, sr = d["experiment"], d["workload"], d["statistical_result"]
    m = sr.get("metric") or {}
    parts = [f"{ex['control']} versus {ex['treatment']} for flag '{ex['flag']}' on {w['application']}"
             + (" (" + ", ".join(f"{k} {w[k + '_us']:g} µs" for k in ("period", "budget")
                               if isinstance(w.get(k + "_us"), (int, float))) + ")"
                if any(isinstance(w.get(k + "_us"), (int, float)) for k in ("period", "budget")) else "") + "."]
    if m:
        parts.append(f"{sr['pairs']} paired blocks: metric change {m.get('delta_pct', 0):+.1f} %, "
                     f"p = {ta.fmt_p(m.get('p'))}, always-valid p = {ta.fmt_p(m.get('p_always_valid'))}.")
    if ex.get("trips"):
        parts.append(f"The guardrail tripped {ex['trips']} time(s); the experiment ended '{ex['state']}'.")
    parts.append(f"Verdict: {sr['verdict']}.")
    parts.append("Platform per the ledger: " + SOURCE_TEXT[d["source"]["classification"]] + ".")
    return " ".join(parts)[:600]


def preview(c: dict) -> dict:
    """What will be shared, field by field, for the person about to share it."""
    ch = (c.get("evidence") or {}).get("chain") or {}
    ent = ch.get("entries") or []
    return {
        "capsule_id": c.get("capsule_id"),
        "title": c.get("title"),
        "execution": c["execution_status"]["meaning"],
        "shared": [
            ["title, summary, pseudonym", "text you chose (scrubbed of paths, hosts, IPs, secrets)"],
            ["platform, twigd version, guardrail settings", "from the ledger"],
            ["workload: app, priority, period, budget", "from the ledger"],
            ["experiment spec and statistics", "from the ledger, recomputable by the recipient"],
            ["declared location", (lambda L: f"{L['label']} ({L['lat']}, {L['lon']}), city precision"
                                   if L else "not shared")(c["publisher"].get("location"))],
            ["declared environment", ", ".join(sorted((c["source"].get("declared") or {}).keys())) or "none"],
            ["binary SHA-256", str(len(c["evidence"].get("binary_hashes") or []))],
            ["ledger lines disclosed", f"{sum(1 for e in ent if 'line' in e)} of {ch.get('length', 0)}"
                                       if ent else "none (report only)"],
            ["raw per-window telemetry", "included" if c["redaction"]["raw_telemetry_included"] else "not included"],
        ],
        "removed": c["redaction"]["removed"],
        "excluded": c["redaction"]["excluded"],
        "withheld_ledger_lines": c["redaction"]["withheld_ledger_lines"],
        "bytes": len(dumps_pretty(c).encode()),
        "published": False,
    }


# --------------------------------------------------------------- validate ---
_S, _I, _N, _B = {"type": "string", "maxLength": 400}, {"type": ["integer", "null"]}, {"type": ["number", "null"]}, \
    {"type": "boolean"}
_SN = {"type": ["string", "null"], "maxLength": 200}
_VAL = {"type": ["string", "integer", "null"], "maxLength": 64}
CAPSULE_SCHEMA = schema.obj(
    ["schema", "schema_version", "capsule_id", "created_at", "title", "summary", "publisher", "source", "workload",
     "guardrail", "experiment", "measurements", "statistical_result", "execution_status", "evidence", "redaction",
     "integrity"],
    schema={"type": "string"}, schema_version={"type": "integer"},
    capsule_id={"type": "string", "pattern": ID_RE.pattern},
    created_at={"type": "string", "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"},
    title={"type": "string", "minLength": 1, "maxLength": 120}, summary={"type": "string", "maxLength": 600},
    publisher=schema.obj(["pseudonym"], pseudonym={"type": "string", "minLength": 1, "maxLength": 40}, note=_S,
                         location=schema.obj(["label", "lat", "lon"], label={"type": "string", "minLength": 1,
                                             "maxLength": 60}, lat={"type": "number", "minimum": -90, "maximum": 90},
                                             lon={"type": "number", "minimum": -180, "maximum": 180}, note=_S)),
    source=schema.obj(["classification", "provenance"], platform=_SN, classification={"type": "string",
                      "enum": list(SOURCE_TEXT)}, twigd_version=_SN, proto=_I, cycles_per_sec=_N,
                      provenance={"type": "string", "enum": ["ledger", "declared"]},
                      declared={"type": "object", "additionalProperties": {"type": ["string", "integer", "null"],
                                                                           "maxLength": 120}}),
    workload=schema.obj(["application"], application=_SN, priority=_I, period_us=_N, budget_us=_N, window_cycles=_I,
                        provenance={"type": "string", "enum": ["ledger", "declared"]}, description=_S),
    guardrail={"type": "object", "additionalProperties": {"type": ["integer", "number", "null"]}},
    experiment=schema.obj(["id", "flag", "control", "treatment"], id={"type": "string", "pattern": r"^[A-Za-z0-9_.-]{1,23}$"},
                          flag={"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,23}$"}, control=_VAL, treatment=_VAL,
                          control_value=_VAL, treatment_value=_VAL, blocks=_I, block_ms=_I, washout_cycles=_I,
                          guard_misses=_I, seed=_I, schedule=_SN, state=_SN, end_reason=_SN, trips=_I),
    measurements={"type": "object"}, statistical_result=schema.obj(["verdict"], True, verdict={
        "type": "string", "pattern": r"^[A-Z_]{2,40}$"}),
    execution_status=schema.obj(["source", "is_simulated", "evidence_included"], source={"type": "string",
                                "enum": list(SOURCE_TEXT)}, is_simulated=_B, evidence_included=_B, meaning=_S),
    evidence=schema.obj(["chain"], chain={"type": ["object", "null"]}, events_file_sha256=_SN,
                        binary_hashes={"type": "array", "maxItems": 32, "items": schema.obj(["binary", "sha256"],
                                       binary={"type": "string", "maxLength": 24},
                                       sha256={"type": "string", "pattern": r"^[0-9a-f]{64}$"})}, note=_S),
    redaction={"type": "object"},
    integrity=schema.obj(["alg", "digest"], alg={"type": "string", "enum": ["sha256"]}, canonical=_S,
                         digest={"type": "string", "pattern": H_RE.pattern}),
)


def _depth(o, d=0) -> int:
    if d > MAX_DEPTH:
        return d
    if isinstance(o, dict):
        return max([_depth(v, d + 1) for v in o.values()] or [d])
    if isinstance(o, list):
        return max([_depth(v, d + 1) for v in o] or [d])
    return d


def _close(a, b, rel=1e-9) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= rel * max(1.0, abs(a), abs(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_close(a[k], b[k], rel) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y, rel) for x, y in zip(a, b, strict=True))
    return a == b


def parse(data: bytes | str) -> dict:
    """Bytes or text -> a capsule dict, with size, encoding, JSON and depth checks.
    Pure data: json.loads with no hooks."""
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    if len(raw) > MAX_BYTES:
        raise CapsuleError(f"capsule is {len(raw)} bytes; the limit is {MAX_BYTES}")
    if raw[:2] in (b"PK", b"\x1f\x8b") or raw[:4] == b"%PDF" or b"\x00" in raw[:4096]:
        raise CapsuleError("not a JSON text file (binary content)")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CapsuleError("capsule is not UTF-8 text") from None
    try:
        c = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise CapsuleError(f"malformed JSON: {e}") from None
    if not isinstance(c, dict):
        raise CapsuleError("a capsule is a JSON object")
    if _depth(c) > MAX_DEPTH:
        raise CapsuleError("capsule is nested too deeply")
    return c


def validate(c: dict) -> dict:
    """Full check of a capsule from someone else. Raises CapsuleError with
    every reason, or returns the recipient's assessment:
      integrity   digest recomputed and matches the id
      chain       disclosed lines verified against the head (or 'not_included')
      rederived   publisher's numbers equal a recomputation from the disclosed lines
      source      execution source, taken from the chain when there is one
      warnings    things a person should know (seq not checkable, injection-like text, ...)"""
    if c.get("schema") != SCHEMA:
        raise CapsuleError(f"not a TWIG capsule (schema {c.get('schema')!r})")
    v = c.get("schema_version")
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise CapsuleError("schema_version must be a positive integer")
    if v > VERSION:
        raise CapsuleError(f"capsule format v{v} is newer than this TWIG supports (v{VERSION}): upgrade TWIG to read it")
    bad = sorted(RECIPIENT_ONLY & set(c) | RECIPIENT_ONLY & set(c.get("execution_status") or {}))
    if bad:
        raise CapsuleError(f"a capsule cannot carry trust decisions ({', '.join(bad)}): each recipient decides those")
    errs = schema.errors(c, CAPSULE_SCHEMA)
    if errs:
        raise CapsuleError(errs[:12])
    loc = c["publisher"].get("location")
    if loc and v < 2:
        raise CapsuleError("publisher.location needs capsule format v2")
    if loc and not all(math.isfinite(loc[k]) for k in ("lat", "lon")):
        raise CapsuleError("publisher.location coordinates must be finite numbers")
    if loc:
        from .geo import _clean
        if _clean(loc["label"]) != loc["label"] or not loc["label"]:
            raise CapsuleError("publisher.location label contains control or invisible characters")
    if loc and any(round(loc[k], 1) != loc[k] for k in ("lat", "lon")):
        raise CapsuleError("publisher.location is finer than city precision (0.1 degree): refused to protect the "
                           "publisher; TWIG never shares a location more precise than a city")
    d = digest_of(c)
    if c["integrity"]["digest"] != d:
        raise CapsuleError("integrity digest does not match the content: the capsule was modified after it was sealed")
    if c["capsule_id"] != "tc1-" + d[:24]:
        raise CapsuleError("capsule_id does not match its digest")
    warnings: list[str] = []
    out = {"integrity": "ok", "digest": d, "chain": "not_included", "rederived": "not_possible",
           "source": "declared_only", "seq_checked": None, "root_h": None, "index": [], "warnings": warnings}
    ch = c["evidence"].get("chain")
    es = c["execution_status"]
    if es["evidence_included"] and not ch:
        raise CapsuleError("execution_status says evidence is included but evidence.chain is empty")
    if ch:
        sl = verify_slice(ch)
        out.update(chain="verified", seq_checked=sl["seq_checked"], root_h=sl["root_h"], index=sl["index"],
                   disclosed=len(sl["lines"]), length=sl["length"])
        if not sl["seq_checked"]:
            warnings.append("this ledger has no seq numbers (older twigd or test double): elided counts are not checkable")
        d2 = derive(sl["lines"], c["experiment"]["id"])
        src = d2["source"]["classification"]
        out["source"] = src
        problems = []
        if es["source"] != src:
            problems.append(f"capsule says source {es['source']!r} but its ledger says {src!r}")
        if es["is_simulated"] != (src != "qnx_target"):
            problems.append("is_simulated contradicts the ledger")
        decl_p = (c["source"].get("declared") or {}).get("platform")
        if decl_p and SOURCES.get(decl_p) != src:
            problems.append(f"declared platform {decl_p!r} contradicts the ledger ({d2['source']['platform']!r})")
        for sec in ("experiment", "workload", "guardrail", "measurements"):
            mine = {k: v for k, v in c[sec].items() if k not in ("provenance", "description")}
            theirs = {k: v for k, v in d2[sec].items() if k in mine}
            if not _close(mine, theirs, 1e-6):
                diff = sorted(k for k in set(mine) | set(theirs) if not _close(mine.get(k), theirs.get(k), 1e-6))
                problems.append(f"{sec} disagrees with the disclosed ledger: {', '.join(diff[:6])}")
        for k in ("platform", "twigd_version", "proto", "cycles_per_sec", "classification"):
            if not _close(c["source"].get(k), d2["source"].get(k)):
                problems.append(f"source.{k} disagrees with the disclosed ledger")
        s1, s2 = c["statistical_result"], d2["statistical_result"]
        for k in ("verdict", "pairs", "trips", "metric", "latency_p99"):
            if not _close(s1.get(k), s2.get(k), 1e-6):
                problems.append(f"statistical_result.{k} disagrees with a recomputation from the evidence "
                                f"(claimed {str(s1.get(k))[:60]}, recomputed {str(s2.get(k))[:60]})")
        if problems:
            raise CapsuleError(problems)
        out["rederived"] = "match"
    else:
        warnings.append("no ledger evidence disclosed: every number is the publisher's report and cannot be rechecked")
        if es["source"] != "declared_only":
            raise CapsuleError("a capsule without evidence must declare source 'declared_only'")
    inj = injection_flags({k: c.get(k) for k in ("title", "summary")} | {"publisher": c["publisher"],
                                                                        "declared": c["source"].get("declared"),
                                                                        "description": c["workload"].get("description")})
    if inj:
        warnings.append(f"text fields contain instruction-like phrases ({'; '.join(inj[:3])}): shown as data only, "
                        "never passed to an agent as instructions")
    out["injection_flags"] = inj
    return out
