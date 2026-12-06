"""TWIG Evidence Spine: one run identity, one normalized event model, shared by Flight Deck, CLI, CI and MCP.

Wraps what already exists instead of replacing it: the TwigBench provenance block (summary.json), the hash-chained
ledger (ledger.py) and the kernel-trace parser (kev.py, ipc.py). A run manifest says WHAT was observed and
HOW (provenance class); `verify()` recomputes everything that can be recomputed.

Provenance classes (never merged): qnx-qemu | qnx-target | linux-sim | model | fixture | unknown.
qnx-target is only claimed when the ledger says platform=qnx and nothing says the run was emulated; whether it is
real hardware is NOT inferred.
"""
from __future__ import annotations
import gzip, hashlib, json, os, pathlib, statistics

from . import ledger, kev, ipc

SCHEMA = "twig.run/1"
ANALYSIS_VERSION = "spine/1"


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _find(d: pathlib.Path, *names):
    for n in names:
        for c in (d / n, *sorted(d.glob(f"*/{n}"))):
            if c.exists():
                return c
    return None


def _json(p):
    try:
        return json.loads(pathlib.Path(p).read_text())
    except (OSError, ValueError):
        return None


def _trace_lines(p):
    return (gzip.open(p, "rt", errors="replace") if str(p).endswith(".gz") else open(p, errors="replace")).read().splitlines()


def classify(platform: str, path: str, summary: dict | None) -> str:
    low = path.lower()
    if platform == "qnx":
        return "qnx-qemu" if "qemu" in low else "qnx-target"
    if platform == "linux-sim" or "linux-sim" in low or "/sim/" in low:
        return "linux-sim"
    return "unknown"


def manifest(path: str) -> dict:
    d = pathlib.Path(path).resolve()
    evp = _find(d, "events.jsonl")
    if not evp:
        raise FileNotFoundError(f"no events.jsonl under {path}")
    lines = evp.read_text().splitlines()
    ver = ledger.verify(lines)
    evs = [json.loads(l) for l in lines if l.strip().startswith("{")]
    start = next((e for e in evs if e.get("ev") == "twigd_start"), {})
    platform = start.get("platform") or next((e.get("platform") for e in evs if e.get("platform")), "unknown")
    top = d if (d / "summary.json").exists() else (d.parent if (d.parent / "summary.json").exists() else None)
    summ = _json(top / "summary.json") if top else None
    prov = (summ or {}).get("provenance", {})
    uname = _find(d, "uname.txt")
    rel = None
    if uname:
        w = uname.read_text().split()
        rel = w[2] if len(w) > 2 and w[0] == "QNX" else None
    cls = classify(platform, str(d), summ)
    limits = []
    if cls == "qnx-qemu":
        limits.append("measured inside QEMU: timing is not a hardware or vehicle timing guarantee")
    if cls == "linux-sim":
        limits.append("Linux emulation of QNX IPC: not QNX evidence")
    if (prov.get("git") or {}).get("dirty_files"):
        limits.append(f"source tree had {prov['git']['dirty_files']} modified file(s) when the run was made")
    if not ver.get("ok"):
        limits.append("ledger hash chain does not verify")
    m = {"schema": SCHEMA, "analysis_version": ANALYSIS_VERSION, "project": "qnx-twig", "scenario": d.name if d.name != "T" else d.parent.name + "/T",
         "provenance_class": cls,
         "source": {"commit": (prov.get("git") or {}).get("commit"), "dirty_files": (prov.get("git") or {}).get("dirty_files")},
         "toolchain": {"compiler": prov.get("compiler"), "build_host": prov.get("host")},
         "target": {"platform": platform, "arch": prov.get("arch"), "qnx_release": rel, "execution": "qemu" if "qemu" in str(d).lower() else "unspecified",
                    "address": None},          # the ssh address in summary.json is deliberately not carried into manifests
         "binaries": prov.get("binaries") or {},
         "files": {"events.jsonl": {"sha256": sha256_file(evp), "events": len(evs)}},
         "ledger": {"ok": bool(ver.get("ok")), "events": ver.get("events"), "head": ver.get("head"), "anchored": ver.get("anchored")},
         "limitations": limits}
    tr = _find(d, "trace.txt.gz", "trace.txt")
    if tr:
        try:
            t = kev.parse(_trace_lines(tr))
            m["files"][tr.name] = {"sha256": sha256_file(tr), "events": t.events, "cycles_per_sec": t.cps,
                                   "span_s": round(((t.last_t or 0) - (t.first_t or 0)) / t.cps, 3) if t.cps else None, "ignored_lines": t.ignored}
            if t.ignored > 0.01 * max(1, t.lines):
                m["limitations"].append(f"{t.ignored} trace lines could not be parsed")
        except (OSError, EOFError, ValueError) as e:       # BadGzipFile is an OSError
            m["files"][tr.name] = {"sha256": sha256_file(tr), "events": None, "unreadable": str(e)}
            m["limitations"].append(f"{tr.name} is unreadable: {e}")
    why = _find(d, "why.json")
    if why:
        m["files"][why.name] = {"sha256": sha256_file(why)}
    m["run_id"] = "run-" + hashlib.sha256(json.dumps({k: m[k] for k in ("scenario", "provenance_class", "source", "files", "ledger")}, sort_keys=True).encode()).hexdigest()[:12]
    return m


def verify(path: str, m: dict) -> list[str]:
    """Problems found re-deriving the manifest from the files on disk (empty list = consistent)."""
    bad = []
    fresh = manifest(path)
    if m.get("schema") != SCHEMA:
        bad.append(f"unknown schema {m.get('schema')!r}")
    for name, rec in m.get("files", {}).items():
        have = fresh["files"].get(name)
        if not have:
            bad.append(f"{name}: missing")
        elif have["sha256"] != rec["sha256"]:
            bad.append(f"{name}: sha256 differs from the manifest")
    if not fresh["ledger"]["ok"]:
        bad.append("ledger hash chain does not verify")
    elif fresh["ledger"]["head"] != m.get("ledger", {}).get("head"):
        bad.append("ledger head differs from the manifest")
    if fresh["provenance_class"] != m.get("provenance_class"):
        bad.append(f"provenance class is {fresh['provenance_class']}, manifest says {m.get('provenance_class')}")
    return bad


# ------------------------------------------------------------ run registry --
def home() -> pathlib.Path:
    return pathlib.Path(os.environ.get("TWIG_HOME") or os.path.expanduser("~/.twig")) / "spine"


def register(path: str) -> dict:
    m = manifest(path)
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    (h / f"{m['run_id']}.json").write_text(json.dumps({"manifest": m, "path": str(pathlib.Path(path).resolve())}, indent=1))
    return m


def runs() -> list[dict]:
    h = home()
    return [json.loads(p.read_text()) for p in sorted(h.glob("run-*.json"))] if h.is_dir() else []


# ------------------------------------------------------ normalized events --
def align(t, led: list[dict]) -> dict:
    """Place the trace clock on the ledger clock from TWIG markers present in both (same seq and kind)."""
    offs = []
    for x in kev.markers(t):
        want = "rollback" if x["kind"] == "rollback" else "rollback_applied"
        le = next((e for e in led if e.get("seq") == x.get("seq") and e.get("ev") == want), None)
        if le and t.cps:
            offs.append(le["t"] - x["t"] * 1e9 / t.cps)
    if not offs:
        return {"aligned": False, "pairs": 0}
    off = statistics.median(offs)
    return {"aligned": True, "pairs": len(offs), "spread_ns": round(max(offs) - min(offs)), "offset_ns": round(off)}


def events(path: str) -> dict:
    """One time-ordered list of observations from the ledger and the kernel trace, each with provenance and a source
    reference. Trace items are placed on the ledger clock when TWIG markers in the trace match ledger lines
    (same seq+kind); otherwise t_ns stays None and the item is flagged unaligned (never guessed)."""
    d = pathlib.Path(path)
    m = manifest(path)
    cls = m["provenance_class"]
    evp = _find(d, "events.jsonl")
    out, led = [], []
    for ln, l in enumerate(evp.read_text().splitlines(), 1):
        try:
            e = json.loads(l)
        except ValueError:
            continue
        led.append(e)
        out.append({"id": f"L{e.get('seq', ln)}", "t_ns": e.get("t"), "kind": e.get("ev"), "source": "ledger", "provenance": cls, "app": e.get("app"),
                    "ref": f"events.jsonl:{ln}", "data": {k: v for k, v in e.items() if k not in ("h", "t", "ev")}})
    align_ = {"aligned": False, "pairs": 0}
    tr = _find(d, "trace.txt.gz", "trace.txt")
    if tr:
        L = _trace_lines(tr)
        t = kev.parse(L)
        mk = kev.markers(t)
        align_ = align(t, led)
        to_ns = (lambda c: round(c * 1e9 / t.cps + align_["offset_ns"])) if align_["aligned"] else (lambda c: None)
        for i, x in enumerate(mk):
            out.append({"id": f"K{i}", "t_ns": to_ns(x["t"]), "kind": "trace_marker:" + x["kind"], "source": "kev-marker", "provenance": cls, "app": x.get("app"),
                        "ref": f"{tr.name}:cycle={x['t']}", "data": {k: v for k, v in x.items() if k not in ("t", "kind")}, "unaligned": not align_["aligned"]})
        rec = ipc.reconstruct(L, t.cps)
        for tx in rec["transactions"]:
            out.append({"id": f"I{tx['lines'][0]}", "t_ns": to_ns(tx["t_send"]), "kind": "ipc", "source": "kev-ipc", "provenance": cls, "app": None,
                        "ref": f"{tr.name}:lines={tx['lines']}", "unaligned": not align_["aligned"],
                        "data": {"client": tx["client"], "server": tx["server"], "reply_latency_ns": round(tx["reply_latency"]), "server_hold_ns": round(tx["server_hold"]),
                                 "nested": tx["parent"] is not None}})
    out.sort(key=lambda e: (e["t_ns"] is None, e["t_ns"] or 0))
    return {"run_id": m["run_id"], "provenance_class": cls, "alignment": align_, "events": out}
