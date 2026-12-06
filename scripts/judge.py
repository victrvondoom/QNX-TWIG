#!/usr/bin/env python3
"""TWIG judge scorecard: every claim, checked by running it, in one command.

    scripts/judge.sh                  # Linux with gcc or clang, make, Python 3.10+
    docker run --rm twig judge        # anywhere Docker runs (see Dockerfile)

Each row is a claim the README makes. The scorecard runs the thing that backs
it, reads the files it produced and marks the claim:

    PASS     ran here, and the produced evidence says what the claim says
    FAIL     ran here, and it did not
    SKIPPED  could not run here (a missing tool); the row says how to run it
    BLOCKED  needs something no script can provide (real QNX hardware and the
             licensed QNX SDP); the row gives the one command that runs it

Everything on Linux runs against target/sim, the Linux emulation of QNX
message passing. That is a SIMULATION: no row here turns it into QNX evidence.
The QNX row is PASS only when the evidence package it reads says
platform=qnx (run with TARGET=root@<ip> and qcc on PATH).

Output: results/judge/SCORECARD.md, results/judge/scorecard.json, and the logs
of every step next to them. Exit status 0 when nothing FAILed.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results", "judge")
TTY = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
COL = {"PASS": "32", "FAIL": "31", "SKIPPED": "33", "BLOCKED": "35", "INFO": "36"}
MARK = {"PASS": "✔", "FAIL": "✘", "SKIPPED": "–", "BLOCKED": "■", "INFO": "·"}


def paint(s: str, status: str) -> str:
    return f"\033[{COL[status]}m{s}\033[0m" if TTY else s


def rel(p: str) -> str:
    return os.path.relpath(p, ROOT)


class Card:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, group: str, claim: str, status: str, detail: str, evidence: str = "", how: str = "") -> None:
        self.rows.append({"group": group, "claim": claim, "status": status, "detail": detail,
                          "evidence": evidence, "how": how})
        line = f"  {paint(MARK[status] + ' ' + status.ljust(7), status)}  {claim}"
        print(line)
        print(f"             {detail}")


def run(name: str, cmd: list[str], cwd: str = ROOT, env: dict | None = None, timeout: int = 900) -> tuple[int, str, str, float]:
    """Run a step, keep its whole output in results/judge/<name>.log."""
    log = os.path.join(OUT, f"{name}.log")
    t0 = time.monotonic()
    e = dict(os.environ)
    e.update(env or {})
    try:
        p = subprocess.run(cmd, cwd=cwd, env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, check=False)
        rc, text = p.returncode, p.stdout
    except subprocess.TimeoutExpired as x:
        rc, text = 124, (x.stdout or "") if isinstance(x.stdout, str) else ""
        text += f"\n[judge] timed out after {timeout}s"
    except FileNotFoundError as x:
        rc, text = 127, f"[judge] {x}"
    with open(log, "w", encoding="utf-8") as f:
        f.write("$ " + " ".join(cmd) + "\n\n" + text)
    return rc, text, log, time.monotonic() - t0


def tail(text: str, n: int = 1) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return " / ".join(lines[-n:])[:220] if lines else "(no output)"


def step(title: str) -> None:
    print(("\n\033[1m" if TTY else "\n") + title + ("\033[0m" if TTY else ""))


def check_build(card: Card) -> bool:
    step("1. Target C code (linux-sim build, -Werror) and its unit tests")
    if not shutil.which("make") or not shutil.which(os.environ.get("CC", "cc")):
        card.add("target", "Target builds with -Werror", "SKIPPED", "make or a C compiler is missing here",
                 "", "install make and gcc (or use the Docker image), then rerun")
        return False
    run("clean", ["make", "-C", "target", "PLATFORM=linux-sim", "clean"])      # a real build, not a cached one
    rc, text, log, dt = run("build", ["make", "-C", "target", "PLATFORM=linux-sim", f"-j{os.cpu_count() or 2}"])
    warnings = len(re.findall(r"warning:", text))
    card.add("target", "Target builds with -Werror (twigd, twigctl, sensorfuse, twigbench)", "PASS" if rc == 0 else "FAIL",
             f"clean build in {dt:.0f}s, exit {rc}, {warnings} warnings" + ("" if rc == 0 else f": {tail(text)}"), rel(log))
    if rc != 0:
        return False
    rc, text, log, dt = run("ctests", ["make", "-C", "target", "PLATFORM=linux-sim", "check"])
    evt = re.search(r'^\{"fails":(\d+)\}$', text, re.M)
    unit = re.search(r'^\{"unit_test":"(\w+)","fails":(\d+)\}$', text, re.M)
    cases = len(re.findall(r'^\{"case":', text, re.M))
    ok = rc == 0 and evt and evt.group(1) == "0" and unit and unit.group(1) == "ok"
    card.add("target", "C unit tests and EVT golden vectors pass", "PASS" if ok else "FAIL",
             f"exit {rc}: EVT golden vectors {cases} cases, fails {evt.group(1) if evt else '?'}; "
             f"unit_test {unit.group(1) if unit else '?'}, fails {unit.group(2) if unit else '?'}", rel(log))
    return True


def check_pytest(card: Card) -> None:
    step("2. Host tests (pytest, ResourceWarning is an error)")
    try:
        import pytest  # noqa: F401
    except ImportError:
        card.add("host", "Host test suite passes", "SKIPPED", "pytest is not installed here",
                 "", "python3 -m pip install pytest, then rerun (the Docker image has it)")
        return
    rc, text, log, dt = run("pytest", [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                        "-W", "error::ResourceWarning",
                                        "-W", "error::pytest.PytestUnraisableExceptionWarning", "tests"],
                            cwd=os.path.join(ROOT, "host"))
    m = re.search(r"(\d+) passed", text)
    bad = re.search(r"(\d+) (failed|error)", text)
    ok = rc == 0 and m and not bad
    card.add("host", "Host test suite passes (agents, gateway, workflow, exchange, pages)", "PASS" if ok else "FAIL",
             f"{dt:.0f}s: {tail(text)}", rel(log))


def verify_file(events: str, head: str | None) -> dict:
    sys.path.insert(0, os.path.join(ROOT, "host"))
    from twig import ledger
    with open(events, encoding="utf-8") as f:
        return ledger.verify(f.readlines(), head)


def tampered_copy(events: str) -> tuple[str, str]:
    """Change one number in one ledger line in the middle; keep the line valid JSON."""
    with open(events, encoding="utf-8") as f:
        lines = f.readlines()
    i = len(lines) // 2
    for j in range(i, len(lines)):
        try:
            d = json.loads(lines[j])
        except ValueError:
            continue
        for k, v in d.items():
            if k not in ("h", "prev", "seq") and isinstance(v, int) and not isinstance(v, bool):
                d[k] = v + 1
                lines[j] = json.dumps(d, separators=(",", ":")) + "\n"
                path = os.path.join(OUT, "tampered-events.jsonl")
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(lines)
                return path, f"line {j + 1}: {k} {v} -> {v + 1}"
    raise RuntimeError("no integer field to change")


def check_evidence(card: Card) -> str | None:
    step("3. Evidence package (scripts/evidence.sh): the demo, the ledger, the guardrail, the statistics")
    target = os.environ.get("TARGET")
    rc, text, log, dt = run("evidence", ["sh", "scripts/evidence.sh"], timeout=1200)
    m = re.search(r"platform: (\S+)\s+->\s+(\S+)", text)
    if rc != 0 or not m:
        card.add("evidence", "Evidence package is produced", "FAIL", f"{dt:.0f}s, exit {rc}: {tail(text, 2)}", rel(log))
        return None
    platform, d = m.group(1), m.group(2)
    card.add("evidence", f"Evidence package is produced ({platform})", "PASS", f"{dt:.0f}s -> {rel(d)}", rel(d))

    def load(name: str):
        p = os.path.join(d, name)
        with open(p, encoding="utf-8") as f:
            return json.load(f) if name.endswith(".json") else f.read()

    try:
        led, bench, prov, rep, con = (load(n) for n in ("ledger.json", "twigbench.json", "provenance.txt",
                                                         "report.md", "console.txt"))
    except (OSError, ValueError) as e:
        card.add("evidence", "Evidence files are readable", "FAIL", str(e), rel(d))
        return None

    ev = os.path.join(d, "events.jsonl")
    card.add("ledger", "The target's ledger is an intact hash chain, ending at the head twigd reported",
             "PASS" if led.get("ok") and led.get("anchored") else "FAIL",
             f"{led.get('events')} events, {led.get('chains')} chain, anchored={led.get('anchored')}, head {str(led.get('head'))[:16]}…",
             rel(os.path.join(d, "ledger.json")))
    try:
        again = verify_file(ev, led.get("head"))
        card.add("ledger", "Re-verified here, independently of the demo", "PASS" if again.get("ok") else "FAIL",
                 f"twig.ledger.verify: ok={again.get('ok')}, {again.get('events')} events, head matches", rel(ev))
        path, what = tampered_copy(ev)
        bad = verify_file(path, led.get("head"))
        card.add("ledger", "Editing one number in the ledger is detected", "PASS" if not bad.get("ok") else "FAIL",
                 f"{what}: verify ok={bad.get('ok')}" + (f" ({str(bad.get('error'))[:90]})" if bad.get("error") else ""), rel(path))
    except Exception as e:  # noqa: BLE001 - a judge wants the row, not a traceback
        card.add("ledger", "Re-verified here", "FAIL", f"{type(e).__name__}: {e}", rel(ev))

    rb = bench.get("rollback") or {}
    card.add("guardrail", "On-target rollback: the guardrail puts the safe variant back every time",
             "PASS" if rb.get("trials") and rb.get("ok") == rb.get("trials") and not rb.get("failed") else "FAIL",
             f"{rb.get('ok')}/{rb.get('trials')} rollbacks succeeded, {rb.get('failed')} failed", rel(os.path.join(d, "twigbench.json")))
    verdicts = dict(re.findall(r"^\| (\S+) \|.*\*\*([A-Z_]+)\*\* \|$", rep, re.M))
    g = verdicts.get("guard-pf")
    card.add("guardrail", "A treatment that blows the deadline is rejected by the guardrail, not by an agent",
             "PASS" if g == "REJECT_TREATMENT_GUARDRAIL" else "FAIL", f"guard-pf verdict: {g}", rel(os.path.join(d, "report.md")))
    latched = re.search(r"== 5\..*?\n(\{.*?\})\n", con, re.S)
    lat = json.loads(latched.group(1)) if latched else {}
    reasons = " ".join(lat.get("reasons") or [])
    card.add("guardrail", "The tripped treatment stays latched: the target refuses to run it again",
             "PASS" if lat.get("ok") is False and "tripped" in reasons else "FAIL",
             f"twigctl answered ok={lat.get('ok')}: {reasons[:90] or 'no answer found'}", rel(os.path.join(d, "console.txt")))
    k = verdicts.get("ab-kalman")
    known = {"SHIP_TREATMENT", "KEEP_CONTROL", "BETTER_BUT_LATENCY_UNPROVEN", "INCONCLUSIVE", "INSUFFICIENT_DATA"}
    card.add("statistics", "Paired switchback blocks give a verdict from the ledger",
             "PASS" if k in known else "FAIL",
             f"ab-kalman verdict: {k}" + ((" (better metric, but its p99 latency is not proven within the margin: not shipped)"
                                          if platform == "qnx" else
                                          " (better metric, but p99 latency not proven on a simulation: the honest answer)")
                                         if k == "BETTER_BUT_LATENCY_UNPROVEN" else ""), rel(os.path.join(d, "report.md")))
    sim = "NOTE=SIMULATION" in prov
    if platform == "qnx":
        card.add("honesty", "The package says where it ran", "PASS" if "platform=qnx" in prov and not sim else "FAIL",
                 "provenance.txt: platform=qnx", rel(os.path.join(d, "provenance.txt")))
    else:
        card.add("honesty", "The package labels itself a SIMULATION, not QNX evidence", "PASS" if sim else "FAIL",
                 next((ln for ln in prov.splitlines() if ln.startswith("NOTE=")), "no NOTE line"), rel(os.path.join(d, "provenance.txt")))
    if target and platform != "qnx":
        card.add("evidence", "TARGET was set but the package is not from QNX", "FAIL", f"platform={platform}", rel(d))
    return d if platform == "qnx" else None


def check_exchange(card: Card) -> None:
    step("4. TWIG Exchange: share an experiment with its evidence; forgeries refused")
    rc, text, log, dt = run("exchange", ["bash", "scripts/exchange-demo.sh"])
    refused = re.findall(r"^\s+REFUSED \(([^)]+)\)", text, re.M)
    card.add("exchange", "A capsule verifies anywhere: digest, hash chain, verdict recomputed from its evidence",
             "PASS" if rc == 0 and "ok=True" in text else "FAIL", f"{dt:.0f}s, exit {rc}", rel(log))
    card.add("exchange", "Forgeries are refused: edited verdict, resealed digest, simulation relabelled as QNX",
             "PASS" if rc == 0 and len(refused) == 3 else "FAIL",
             f"{len(refused)}/3 refused: " + "; ".join(refused), rel(log))


def check_browser(card: Card, skip: bool) -> None:
    step("5. The console in a real browser (headless Chromium)")
    how = "install node and playwright (npm i playwright && npx playwright install chromium), then rerun"
    if skip:
        card.add("browser", "Landing, sign-in gate, approvals, Cast, Exchange in a browser", "SKIPPED", "--no-browser", "", how)
        return
    node = shutil.which("node")
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True, check=False) if node else None
    if not probe or probe.returncode != 0:
        card.add("browser", "Landing, sign-in gate, approvals, Cast, Exchange in a browser", "SKIPPED",
                 "node or playwright is not available here", "", how)
        return
    shots = os.path.join(OUT, "browser")
    shutil.rmtree(shots, ignore_errors=True)      # the check seeds its store here: start from an empty one every run
    os.makedirs(shots)
    rc, text, log, dt = run("browser", ["bash", "scripts/ui-exchange-check.sh"],
                            env={"OUT": shots, "PORT": os.environ.get("JUDGE_PORT", "8797")}, timeout=600)
    passed = rc == 0 and "UI CHECK PASSED" in text
    card.add("browser", "Landing, sign-in gate, approvals, Cast, Exchange, contrast, phone layout in a browser",
             "PASS" if passed else "FAIL",
             f"{dt:.0f}s: UI CHECK PASSED, screenshots in {rel(shots)}" if passed else f"{dt:.0f}s: {tail(text, 2)}",
             rel(log))


def check_qnx(card: Card, qnx_dir: str | None) -> None:
    step("6. A real QNX target")
    cmd = "source ~/qnx800/qnxsdp-env.sh && TARGET=root@<board-ip> scripts/judge.sh"
    if qnx_dir:
        try:
            with open(os.path.join(qnx_dir, "uname.txt"), encoding="utf-8") as f:
                where = f.read().strip()
        except OSError:
            where = "uname.txt missing"
        card.add("qnx", "The same demo, built with qcc, runs on a QNX 8.0 target", "PASS",
                 f"the evidence package above came from the target (platform=qnx); uname: {where}", rel(qnx_dir))
        return
    have = shutil.which("qcc") is not None
    card.add("qnx", "The same demo, built with qcc, runs on a QNX 8.0 target", "BLOCKED",
             ("qcc found, but TARGET is not set" if have else
              "needs the licensed QNX SDP 8.0 (qcc) and a QNX board or VM; not run yet, so nothing here is QNX evidence"),
             "docs/QNX_TARGET_VERIFICATION.md", cmd)


def write(card: Card, started: float) -> None:
    counts = {s: sum(r["status"] == s for r in card.rows) for s in ("PASS", "FAIL", "SKIPPED", "BLOCKED")}
    git = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    meta = {"when": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "commit": git or "unknown",
            "dirty": bool(dirty), "host": f"{os.uname().sysname} {os.uname().machine}",
            "python": sys.version.split()[0], "seconds": round(time.monotonic() - started),
            "in_docker": os.path.exists("/.dockerenv"), "counts": counts}
    with open(os.path.join(OUT, "scorecard.json"), "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": card.rows}, f, indent=1)
    esc = lambda s: str(s).replace("|", "\\|")  # noqa: E731
    qnx_ran = any(r["group"] == "qnx" and r["status"] == "PASS" for r in card.rows)
    md = [
        "# TWIG judge scorecard", "",
        f"Run {meta['when']} on {meta['host']}{' (Docker)' if meta['in_docker'] else ''}, commit `{meta['commit']}`"
        f"{' with local changes' if meta['dirty'] else ''}, in {meta['seconds']} s, by `scripts/judge.sh`.", "",
        f"**{counts['PASS']} PASS · {counts['FAIL']} FAIL · {counts['SKIPPED']} SKIPPED · {counts['BLOCKED']} BLOCKED**", "",
        "Every row was produced by running the thing it describes on this machine and reading the files it wrote; "
        "the evidence column points at them (paths relative to the repository). " + (
            "**The evidence package in this run came from a QNX target** (`platform=qnx`, built with `qcc`); its "
            "`uname` is in the QNX row. A QNX virtual machine is a real QNX system but not hardware: its timings are "
            "indicative only." if qnx_ran else
            "On Linux the target runs on `target/sim`, a Linux emulation of QNX message passing: a **SIMULATION**, "
            "labelled as such in its own provenance. The QNX row stays BLOCKED until the same command runs against "
            "a QNX target (`TARGET=root@<ip>`)."), "",
        "| | Claim | Result | Evidence |", "|---|---|---|---|",
    ]
    for r in card.rows:
        res = esc(r["detail"]) + (f"<br>**To run it:** `{esc(r['how'])}`" if r["how"] else "")
        md.append(f"| {MARK[r['status']]} **{r['status']}** | {esc(r['claim'])} | {res} | {('`' + esc(r['evidence']) + '`') if r['evidence'] else ''} |")
    md += ["", "Status: PASS ran here and the evidence agrees · FAIL ran here and it did not · "
           "SKIPPED a tool is missing here (the row says which) · BLOCKED needs a QNX target (board or VM) and the licensed SDP.", ""]
    with open(os.path.join(OUT, "SCORECARD.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    line = "  ".join(paint(f"{counts[s]} {s}", s) for s in counts)
    print(f"\n{line}   ({meta['seconds']} s)\nScorecard: {rel(os.path.join(OUT, 'SCORECARD.md'))}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-browser", action="store_true", help="skip the headless-browser check")
    ap.add_argument("--no-tests", action="store_true", help="skip the host test suite (fastest look)")
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    started = time.monotonic()
    print("TWIG judge scorecard: runs every claim, then writes results/judge/SCORECARD.md")
    card = Card()
    built = check_build(card)
    if args.no_tests:
        card.add("host", "Host test suite passes", "SKIPPED", "--no-tests", "", "scripts/judge.sh")
    else:
        check_pytest(card)
    qnx = check_evidence(card) if built else None
    check_exchange(card)
    check_browser(card, args.no_browser)
    check_qnx(card, qnx)
    write(card, started)
    return 1 if any(r["status"] == "FAIL" for r in card.rows) else 0


if __name__ == "__main__":
    sys.exit(main())
