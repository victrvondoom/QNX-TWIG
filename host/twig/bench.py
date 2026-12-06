"""TwigBench — host workbench for QNX-Twig.

  python3 -m twig bench doctor [--target USER@HOST]
  python3 -m twig bench build [--platform qnx|linux-sim] [--arch x86_64]
  python3 -m twig bench list
  python3 -m twig bench run [ID ... | all] [--platform linux-sim] [--target USER@HOST --arch x86_64] [--out DIR]
  python3 -m twig bench report DIR [--markdown]
  python3 -m twig bench compare DIR_A DIR_B

`run` executes scenarios A–K and T (twig/scenarios.py) on a QNX target over ssh, or
locally against the Linux SIMULATION build. The platform recorded in the
results is the one twigd reports about itself (compiled in: "qnx" or
"linux-sim"), not what the operator claims. Every run directory holds the
script that ran, the raw ledger, the application summary, twigctl replies,
the verdict with each criterion's evidence, and provenance (git commit,
binary SHA-256, compiler).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform as pyplatform
import shutil
import subprocess
import sys
import time

from . import kev, ledger
from .scenarios import SCENARIOS, Evidence

ROOT = pathlib.Path(__file__).resolve().parents[2]
TARGET_DIR = ROOT / "target"
BINS = ("twigd", "twigctl", "ecu_thermal", "twigload", "sensorfuse", "twigbench", "evt_test")
RUN_BINS = ("twigd", "twigctl", "ecu_thermal", "twigload")
TRACE_TOOLS = ("tracelogger", "traceprinter")    # QNX target utilities, used by scenario T


def _sh(cmd, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _git() -> dict:
    try:
        c = _sh(["git", "-C", str(ROOT), "rev-parse", "HEAD"]).stdout.strip()
        d = len(_sh(["git", "-C", str(ROOT), "status", "--porcelain"]).stdout.splitlines())
        return {"commit": c or None, "dirty_files": d}
    except OSError:
        return {"commit": None}


def bindir(platform: str, arch: str) -> pathlib.Path:
    return TARGET_DIR / "build" / ("linux-sim" if platform == "linux-sim" else arch)


def trace_tools(arch: str, qnx_target: str | None = None) -> dict[str, pathlib.Path]:
    """tracelogger and traceprinter built for the target, from the SDP
    ($QNX_TARGET/<arch>/...), when present. An image made with mkqnximage may
    not include them; scenario T then uses these copies (it prefers the
    target's own). Absent from the SDP: nothing is copied and T says so."""
    qt = qnx_target or os.environ.get("QNX_TARGET")
    found: dict[str, pathlib.Path] = {}
    for tool in TRACE_TOOLS:
        for sub in ("usr/sbin", "usr/bin", "sbin", "bin"):
            p = pathlib.Path(qt or "/nonexistent") / arch / sub / tool
            if p.is_file():
                found[tool] = p
                break
    return found


def host_traceprinter() -> str | None:
    """A traceprinter that runs on this host, if the SDP has one (not verified
    that every SDP install ships it: absent is handled)."""
    qh = os.environ.get("QNX_HOST")
    cand = pathlib.Path(qh) / "usr/bin/traceprinter" if qh else None
    return shutil.which("traceprinter") or (str(cand) if cand and cand.is_file() else None)


# ----------------------------------------------------------------- doctor --
def doctor(target: str | None = None) -> dict:
    qh, qt = os.environ.get("QNX_HOST"), os.environ.get("QNX_TARGET")
    qcc = shutil.which("qcc")
    out = {
        "qnx_sdp": {
            "QNX_HOST": qh, "QNX_TARGET": qt, "qcc": qcc,
            "qcc_version": (_sh([qcc, "-V"]).stderr.strip().splitlines() or [None])[0] if qcc else None,
            "headers": bool(qt and (pathlib.Path(qt) / "usr/include/sys/neutrino.h").exists()),
            "ready": bool(qh and qt and qcc),
            "fix": None if (qh and qt and qcc) else
            "install QNX SDP 8.0 (myQNX licence) and `source ~/qnx800/qnxsdp-env.sh`",
            "trace_tools": {a: {k: str(v) for k, v in trace_tools(a).items()} for a in ("x86_64", "aarch64le")}
            if qt else {},
        },
        "linux_sim": {"cc": shutil.which("cc") or shutil.which("gcc"),
                      "built": all((bindir("linux-sim", "") / b).exists() for b in RUN_BINS)},
        "builds": {d.name: sorted(p.name for p in d.iterdir() if p.is_file() and os.access(p, os.X_OK))
                   for d in (TARGET_DIR / "build").glob("*") if d.is_dir()} if (TARGET_DIR / "build").exists() else {},
        "python": sys.version.split()[0],
        "host": f"{pyplatform.system()} {pyplatform.machine()}",
        "mkqnximage": shutil.which("mkqnximage"),
        "qemu": shutil.which("qemu-system-x86_64") or shutil.which("qemu-system-aarch64"),
    }
    if target:
        r = _sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", target, "uname -a"], timeout=20)
        out["target"] = {"host": target, "reachable": r.returncode == 0,
                         "uname": r.stdout.strip() or None, "error": r.stderr.strip()[:200] or None}
    return out


# ------------------------------------------------------------------ build --
def build(platform: str = "linux-sim", arch: str = "x86_64", out_dir: pathlib.Path | None = None) -> dict:
    args = ["make", "-C", str(TARGET_DIR), f"PLATFORM={platform}", f"ARCH={arch}", "all"]
    t0 = time.time()
    r = _sh(args)
    log = r.stdout + r.stderr
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"build-{platform}.log").write_text(log)
    errors = [l for l in log.splitlines() if "error" in l.lower()][:20]
    return {"platform": platform, "arch": arch, "ok": r.returncode == 0, "seconds": round(time.time() - t0, 1),
            "command": " ".join(args), "errors": errors,
            "binaries": {b: _sha(bindir(platform, arch) / b) for b in BINS if (bindir(platform, arch) / b).exists()}}


def _sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# -------------------------------------------------------------- evidence --
def collect(d: pathlib.Path) -> Evidence:
    lines = (d / "events.jsonl").read_text().splitlines() if (d / "events.jsonl").exists() else []
    events = []
    for l in lines:
        try:
            events.append(json.loads(l))
        except ValueError:
            pass
    app = None
    if (d / "app.out").exists():
        for l in (d / "app.out").read_text().splitlines():
            if l.startswith('{"app"'):
                app = json.loads(l)
    ctl = {}
    for p in d.glob("ctl-*.json"):
        ctl[p.stem[4:]] = _last_json(p.read_text())
    for p in d.glob("final_*.json"):
        ctl[p.stem] = _last_json(p.read_text())
    files = {p.name: p.read_text(errors="replace")[:20000] for p in d.glob("*.out")}
    lv = ledger.verify(lines) if lines else {"ok": False, "error": "no ledger"}
    anchor = (ctl.get("final_status") or {}).get("ledger") or {}
    if anchor.get("head"):
        lv["anchor"] = anchor
        # the anchor names one line: the event with that seq must carry that h
        lv["anchored"] = any(e.get("seq") == anchor.get("seq") and e.get("h") == anchor["head"] for e in events)
    trace = None
    tt = d / "trace.txt"                     # scenario T on QNX: traceprinter's text of the kernel trace
    if tt.exists() or tt.with_suffix(".txt.gz").exists():   # committed evidence keeps it gzipped
        with kev.open_text(tt if tt.exists() else tt.with_suffix(".txt.gz")) as f:
            trace = kev.analyze(f, events, lv, kev.read_names(d / "pids.txt"))
    return Evidence(events, app, ctl, files, lv, trace)


def _last_json(text: str) -> dict:
    for l in reversed(text.strip().splitlines()):
        if l.startswith("{"):
            try:
                return json.loads(l)
            except ValueError:
                return {"ok": False, "error": "unparseable reply"}
    return {"ok": False, "error": text.strip()[:200]}


def judge(sc, ev: Evidence) -> dict:
    results = []
    for name, fn in sc.criteria:
        try:
            ok, detail = fn(ev)
        except Exception as e:  # noqa: BLE001 - a crashing criterion is a failed criterion
            ok, detail = False, f"criterion error: {type(e).__name__}: {e}"
        results.append({"criterion": name, "ok": ok, "evidence": detail})
    verdict = "FAIL" if any(r["ok"] is False for r in results) else \
        "INCONCLUSIVE" if any(r["ok"] is None for r in results) else "PASS"
    start = next((e for e in ev.events if e.get("ev") == "twigd_start"), {})
    ws = [e for e in ev.events if e.get("ev") == "window"]
    return {"scenario": sc.id, "title": sc.title, "verdict": verdict, "platform": start.get("platform", "unknown"),
            "twigd_version": start.get("version"), "criteria": results,
            "measurements": {"windows": len(ws), "cycles": sum(w["cycles"] for w in ws),
                             "deadline_misses": sum(w["misses"] for w in ws),
                             "max_cycle_us": max((w["max_ns"] for w in ws), default=0) / 1000,
                             "p99_window_p99_us": _pct(sorted(w["p99_ns"] for w in ws), .99) / 1000,
                             "rollbacks": [{k: e.get(k) for k in ("key", "from", "to", "mode")}
                                           for e in ev.events if e.get("ev") == "rollback"],
                             "rollback_applied": [{k: e.get(k) for k in ("latency_us", "detect_us", "before_first_miss")}
                                                  for e in ev.events if e.get("ev") == "rollback_applied"],
                             "ledger_events": len(ev.events), "app": ev.app}}


def _pct(v, q):
    return v[min(len(v) - 1, int(q * len(v)))] if v else 0


# -------------------------------------------------------------------- run --

def _qcc_variant(arch: str) -> str | None:
    """The qcc variant the build used, e.g. "qcc 12.2.0,gcc_ntox86_64 (default)".
    `qcc -V` lists every installed variant after a header line; the header is
    not the compiler."""
    r = _sh(["qcc", "-V"])
    for line in (r.stdout + r.stderr).splitlines():
        parts = line.split()
        if parts and parts[0].endswith(f"gcc_nto{arch}"):
            return "qcc " + " ".join(parts)
    return None

def run(ids: list[str], platform: str = "linux-sim", target: str | None = None, arch: str = "x86_64",
        out: pathlib.Path | None = None, log=print) -> dict:
    ids = list(SCENARIOS) if not ids or ids == ["all"] else ids
    unknown = [i for i in ids if i not in SCENARIOS]
    if unknown:
        raise SystemExit(f"unknown scenario(s) {unknown}; see `twig bench list`")
    if target:
        platform = "qnx"
    bd = bindir(platform, arch)
    missing = [b for b in RUN_BINS if not (bd / b).exists()]
    if missing:
        raise SystemExit(f"missing {missing} in {bd}: run `python3 -m twig bench build --platform {platform}`")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = out or ROOT / "results" / "twigbench" / f"{platform}-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    prov = {"git": _git(), "requested_platform": platform, "target": target, "arch": arch,
            "binaries": {b: _sha(bd / b) for b in RUN_BINS}, "host": pyplatform.platform(),
            "compiler": (_sh(["cc", "--version"]).stdout.splitlines() or [None])[0] if platform == "linux-sim"
            else _qcc_variant(arch) if shutil.which("qcc") else None,
            "started": stamp}
    if target:
        _remote(["ssh", "-o", "BatchMode=yes", target, "rm -rf /tmp/twigbench && mkdir -p /tmp/twigbench/bin"])
        _remote(["scp", "-q", "-o", "BatchMode=yes", *[str(bd / b) for b in RUN_BINS], f"{target}:/tmp/twigbench/bin/"])
        tools = trace_tools(arch) if "T" in ids else {}
        if tools:
            _remote(["scp", "-q", "-o", "BatchMode=yes", *map(str, tools.values()), f"{target}:/tmp/twigbench/bin/"])
        prov["trace_tools_copied"] = {k: str(v) for k, v in tools.items()}
    summary = []
    for sid in ids:
        sc = SCENARIOS[sid]
        d = out / sid
        d.mkdir(parents=True, exist_ok=True)
        (d / "script.sh").write_text(sc.script())
        log(f"[{sid}] {sc.title} (~{sc.seconds:.0f}s) ...")
        t0 = time.time()
        if target:
            rd = f"/tmp/twigbench/out/{sid}"
            _remote(["scp", "-q", "-o", "BatchMode=yes", str(d / "script.sh"), f"{target}:/tmp/twigbench/{sid}.sh"])
            r = _sh(["ssh", "-o", "BatchMode=yes", target, f"sh /tmp/twigbench/{sid}.sh /tmp/twigbench/bin {rd}"],
                    timeout=sc.seconds * 4 + 60)
            _remote(["scp", "-q", "-r", "-o", "BatchMode=yes", f"{target}:{rd}/.", str(d)])
        else:
            env = {**os.environ, "TWIG_NAME": f"tb{os.getpid()}{sid.lower()}"}
            r = _sh(["sh", str(d / "script.sh"), str(bd), str(d)], env=env, timeout=sc.seconds * 4 + 60)
        (d / "console.txt").write_text(r.stdout + r.stderr)
        _print_trace_on_host(d, log)
        ev = collect(d)
        if ev.trace is not None:
            (d / "why.json").write_text(json.dumps(ev.trace, indent=2) + "\n")
            (d / "why.md").write_text(kev.markdown(ev.trace))
        v = judge(sc, ev)
        v["seconds"] = round(time.time() - t0, 1)
        (d / "verdict.json").write_text(json.dumps(v, indent=2) + "\n")
        summary.append(v)
        log(f"[{sid}] {v['verdict']} on {v['platform']}" + "".join(
            f"\n      {'ok  ' if c['ok'] else 'FAIL' if c['ok'] is False else '??  '} {c['criterion']}"
            for c in v["criteria"]))
    platforms = sorted({v["platform"] for v in summary})
    res = {"twigbench": "0.2", "platform": platforms[0] if len(platforms) == 1 else platforms,
           "simulation": "linux-sim" in platforms,
           "note": "SIMULATION: Linux emulation of QNX IPC (target/sim). Not QNX evidence." if "linux-sim" in platforms
           else "Measured on QNX.", "provenance": prov,
           "verdicts": {v["scenario"]: v["verdict"] for v in summary}, "scenarios": summary}
    (out / "summary.json").write_text(json.dumps(res, indent=2) + "\n")
    (out / "summary.md").write_text(markdown(res))
    log(f"results: {out}")
    return res


def _print_trace_on_host(d: pathlib.Path, log) -> None:
    """A trace.kev came back without trace.txt (no traceprinter on the
    target): print it with the host's traceprinter, if the SDP has one."""
    kev_file, txt = d / "trace.kev", d / "trace.txt"
    if not kev_file.exists() or txt.exists():
        return
    tp = host_traceprinter()
    note = f"host traceprinter: {tp}" if tp else "host traceprinter: none found; trace.kev not printed"
    if tp:
        r = _sh([tp, "-n", "-f", str(kev_file), "-o", str(txt)], timeout=600)
        note += f" exit {r.returncode}"
    with open(d / "trace.out", "a", encoding="utf-8") as f:
        f.write(note + "\n")
    log(f"      {note}")


def _remote(cmd):
    r = _sh(cmd, timeout=300)
    if r.returncode != 0:
        raise SystemExit(f"{' '.join(cmd[:2])} failed: {r.stderr.strip()[:300]}")


# ----------------------------------------------------------------- report --
def markdown(res: dict) -> str:
    p = res["provenance"]
    out = [f"# TwigBench results — platform `{res['platform']}`", ""]
    if res.get("simulation"):
        out += ["> **SIMULATION.** These runs used the Linux emulation of QNX message passing "
                "(`target/sim/qnxsim.c`): no priority inheritance, Linux scheduler, CLOCK_MONOTONIC "
                "instead of ClockCycles. They exercise the real twigd/libtwig logic but are **not QNX evidence**.", ""]
    out += [f"git `{(p.get('git') or {}).get('commit')}` (dirty files: {(p.get('git') or {}).get('dirty_files')}), "
            f"compiler `{p.get('compiler')}`, started {p.get('started')}", "",
            "| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |", "|---|---|---|---|---|---|"]
    for v in res["scenarios"]:
        m = v["measurements"]
        rb = ", ".join(f"{r['key']}:{r['mode']}" for r in m["rollbacks"]) or "–"
        out.append(f"| {v['scenario']} {v['title']} | **{v['verdict']}** | {m['windows']} | {m['deadline_misses']} | "
                   f"{m['max_cycle_us']:.0f} | {rb} |")
    out.append("")
    for v in res["scenarios"]:
        out.append(f"## {v['scenario']}. {v['title']} — {v['verdict']}")
        for c in v["criteria"]:
            mark = "✅" if c["ok"] else "❌" if c["ok"] is False else "⚠️ inconclusive"
            ev = c["evidence"] if isinstance(c["evidence"], str) else json.dumps(c["evidence"], default=str)
            out.append(f"- {mark} {c['criterion']}: {ev[:300]}")
        out.append("")
    return "\n".join(out)


def compare(a: pathlib.Path, b: pathlib.Path) -> dict:
    ra, rb = (json.loads((x / "summary.json").read_text()) for x in (a, b))
    va = {v["scenario"]: v for v in ra["scenarios"]}
    vb = {v["scenario"]: v for v in rb["scenarios"]}
    rows = []
    for sid in sorted(set(va) | set(vb)):
        x, y = va.get(sid), vb.get(sid)
        rows.append({"scenario": sid,
                     "a": x and {"verdict": x["verdict"], "platform": x["platform"], "misses": x["measurements"]["deadline_misses"],
                                 "max_cycle_us": x["measurements"]["max_cycle_us"]},
                     "b": y and {"verdict": y["verdict"], "platform": y["platform"], "misses": y["measurements"]["deadline_misses"],
                                 "max_cycle_us": y["measurements"]["max_cycle_us"]},
                     "verdict_changed": bool(x and y and x["verdict"] != y["verdict"])})
    return {"a": str(a), "b": str(b), "platforms": [ra["platform"], rb["platform"]], "rows": rows}


# -------------------------------------------------------------------- cli --
def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="twig bench", description=__doc__.split("\n\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("doctor")
    p.add_argument("--target")
    p = sp.add_parser("build")
    p.add_argument("--platform", default="linux-sim", choices=["qnx", "linux-sim"])
    p.add_argument("--arch", default="x86_64")
    sp.add_parser("list")
    p = sp.add_parser("run")
    p.add_argument("ids", nargs="*")
    p.add_argument("--platform", default="linux-sim", choices=["qnx", "linux-sim"])
    p.add_argument("--target")
    p.add_argument("--arch", default="x86_64")
    p.add_argument("--out")
    p = sp.add_parser("report")
    p.add_argument("dir")
    p.add_argument("--markdown", action="store_true")
    p = sp.add_parser("compare")
    p.add_argument("a")
    p.add_argument("b")
    o = ap.parse_args(argv)
    if o.cmd == "doctor":
        print(json.dumps(doctor(o.target), indent=2))
    elif o.cmd == "build":
        r = build(o.platform, o.arch, ROOT / "results")
        print(json.dumps(r, indent=2))
        return 0 if r["ok"] else 1
    elif o.cmd == "list":
        for s in SCENARIOS.values():
            print(f"{s.id:3} {s.title}\n    {s.purpose}\n    expected: {s.expected}")
    elif o.cmd == "run":
        r = run(o.ids, o.platform, o.target, o.arch, pathlib.Path(o.out) if o.out else None,
                log=lambda m: print(m, file=sys.stderr))
        print(json.dumps(r["verdicts"], indent=2))
        return 1 if "FAIL" in r["verdicts"].values() else 0
    elif o.cmd == "report":
        res = json.loads((pathlib.Path(o.dir) / "summary.json").read_text())
        print(markdown(res) if o.markdown else json.dumps(res["verdicts"], indent=2))
    elif o.cmd == "compare":
        print(json.dumps(compare(pathlib.Path(o.a), pathlib.Path(o.b)), indent=2))
    return 0
