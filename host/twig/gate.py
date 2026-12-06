"""TWIG CI gate: one pass/fail verdict for a pipeline, recomputed from the evidence.

  python3 -m twig gate DIR [--policy FILE] [--require-platform qnx|linux-sim|any]
                           [--sarif OUT] [--junit OUT] [--json OUT] [--markdown OUT]

DIR is an evidence package (scripts/evidence.sh: events.jsonl, provenance.txt,
final_status.json, ...) or a TwigBench results directory (summary.json and one
folder per scenario). Nothing stored in DIR is believed on its own word:

  * every ledger is re-verified with twig.ledger (hash chain, seq numbers) and
    checked against the {seq, head} anchor twigd reported in its last reply;
  * the platform is the one twigd wrote into its own hash-chained ledger
    (twig.capsule's rule); a provenance.txt, summary.json or twigbench.json that
    says otherwise is a relabelled simulation and is refused;
  * experiment verdicts are recomputed with the existing analyser
    (twig_analyze.summarise, the same code as report.md and report.html), and
    scenario verdicts with TwigBench's own criteria (bench.collect + bench.judge);
    a stored verdict that disagrees with the recomputation is refused;
  * the policy (docs/CI_GATE.md, examples/twig-gate-policy.json) is applied to
    the recomputed results only.

Exit status: 0 pass; 1 policy violation; 2 evidence invalid, tampered or
unreadable (or the gate could not run: a bad policy file). Reports: SARIF 2.1.0
(for code scanning), JUnit XML, JSON and Markdown. Standard library only.

What it cannot show: who produced the evidence. A hash chain proves that the
files are consistent with one another, not that a real twigd on real hardware
wrote them; anyone who rewrites a whole ledger, recomputes every hash and edits
the anchor to match is not detected. That needs signatures, which TWIG does
not have yet.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import pathlib
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass

from . import __version__, bench, capsule, ledger
from .scenarios import SCENARIOS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402

GATE = "twig-gate/1"
PLATFORMS = ("qnx", "linux-sim", "any")
# capsule.py's classification of twigd's own platform label -> the platform name used here
CLASS_TO_PLATFORM = {"qnx_target": "qnx", "linux_sim": "linux-sim", "host_test_double": "test-double",
                     "unknown": "unknown"}
VERDICTS = ("SHIP_TREATMENT", "KEEP_CONTROL", "BETTER_BUT_LATENCY_UNPROVEN", "INCONCLUSIVE",
            "INSUFFICIENT_DATA", "REJECT_TREATMENT_GUARDRAIL", "ABORTED")

DEFAULT_POLICY: dict = {
    "require_platform": "any",
    "ledger": {"missing_anchor": "warn"},
    "experiments": {
        "forbidden_verdicts": [],
        "warn_verdicts": ["BETTER_BUT_LATENCY_UNPROVEN", "INCONCLUSIVE", "INSUFFICIENT_DATA", "ABORTED"],
        "expect": {},
    },
    "rollbacks": {"max_count": None, "max_latency_us": None, "ignore_apps": ["twigbench"],
                  "require_benchmark_ok": True},
    "scenarios": {"inconclusive": "warn", "required": []},
}

# id -> (name, short description, help). Levels are per result, not per rule.
RULES: dict[str, tuple[str, str, str]] = {
    "TG001": ("EvidenceReadable", "The evidence directory has the files the gate needs, and they parse",
              "An evidence package needs events.jsonl and provenance.txt; a TwigBench directory needs "
              "summary.json and an events.jsonl for every scenario it lists."),
    "TG002": ("LedgerChain", "Every ledger is an intact SHA-256 hash chain with consecutive seq numbers",
              "Recomputed with twig.ledger.verify. An edited, inserted, reordered or deleted line breaks it."),
    "TG003": ("LedgerAnchor", "The ledger holds the head twigd reported in its last reply ({seq, head})",
              "final_status.json carries twigd's {seq, head}; that line must be in the ledger with that hash. "
              "Without an anchor, a truncated tail cannot be detected (policy ledger.missing_anchor)."),
    "TG004": ("StoredResultsAgree", "Stored results agree with a recomputation from the evidence",
              "ledger.json, report.md, report.html, twigbench.json, summary.json and verdict.json are claims; "
              "the gate recomputes each from the ledgers and refuses the evidence if they disagree."),
    "TG005": ("PlatformConsistent", "The declared platform is the one twigd recorded in its own ledger",
              "provenance.txt, twigbench.json and summary.json must agree with the platform in the hash-chained "
              "ledger (same rule as TWIG Exchange): a simulation relabelled as QNX is refused."),
    "TG006": ("PlatformRequired", "The evidence comes from the required platform",
              "--require-platform qnx is met only by a ledger twigd built for QNX wrote. linux-sim is the Linux "
              "emulation of QNX IPC and never satisfies it."),
    "TG007": ("UnsafeNotShippable", "No treatment that tripped the guardrail, was aborted, or has unproven p99 "
                                    "latency is marked shippable",
              "Shippable means SHIP_TREATMENT. It needs no guardrail trip, a completed experiment, a significant "
              "improvement and proven p99 latency non-inferiority (twig_analyze). A stored SHIP_TREATMENT the "
              "evidence does not support is refused."),
    "TG008": ("ExperimentVerdictPolicy", "Recomputed experiment verdicts satisfy the policy",
              "policy experiments.expect, forbidden_verdicts and warn_verdicts."),
    "TG009": ("RollbackLimits", "Guardrail rollbacks stay within the policy's count and latency limits",
              "Counted from rollback_applied events in the ledger (one per rollback the application applied); "
              "policy rollbacks.max_count, max_latency_us, ignore_apps."),
    "TG010": ("RollbackBenchmark", "Every timed on-target rollback trial succeeded",
              "twigbench.json's rollback benchmark: ok == trials and failed == 0, and the ledger records at least "
              "that many twigbench rollbacks (policy rollbacks.require_benchmark_ok)."),
    "TG011": ("ScenarioVerdict", "TwigBench scenarios pass",
              "Each scenario verdict is recomputed with its own criteria. FAIL fails the gate; INCONCLUSIVE "
              "follows policy scenarios.inconclusive."),
    "TG012": ("SimulationShippable", "A shippable verdict measured on linux-sim is flagged",
              "On linux-sim the p99 latency proof comes from Linux scheduling, so it says nothing about QNX."),
}


@dataclass
class Finding:
    rule: str
    level: str                  # "pass" | "warning" | "error"
    message: str
    file: str | None = None     # relative to DIR
    line: int | None = None
    invalid: bool = False       # the evidence is invalid or tampered: exit 2


class PolicyError(ValueError):
    pass


# ------------------------------------------------------------------ policy --
def load_policy(path: str | None) -> dict:
    """DEFAULT_POLICY, overridden key by key by the file. Keys starting with
    '_' are comments; any other unknown key is an error (a typo must not
    silently loosen the gate)."""
    pol = json.loads(json.dumps(DEFAULT_POLICY))
    if not path:
        return pol
    try:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
    except (OSError, ValueError) as e:
        raise PolicyError(f"policy {path}: {e}") from None
    if not isinstance(user, dict):
        raise PolicyError(f"policy {path}: must be a JSON object")
    for k, v in user.items():
        if k.startswith("_"):
            continue
        if k not in pol:
            raise PolicyError(f"policy {path}: unknown key {k!r}")
        if isinstance(pol[k], dict):
            if not isinstance(v, dict):
                raise PolicyError(f"policy {path}: {k} must be an object")
            for kk, vv in v.items():
                if kk.startswith("_"):
                    continue
                if kk not in pol[k]:
                    raise PolicyError(f"policy {path}: unknown key {k}.{kk}")
                pol[k][kk] = vv
        else:
            pol[k] = v
    _check_policy(pol, path)
    return pol


def _check_policy(p: dict, path: str) -> None:
    def bad(msg):
        raise PolicyError(f"policy {path}: {msg}")
    if p["require_platform"] not in PLATFORMS:
        bad(f"require_platform must be one of {PLATFORMS}")
    if p["ledger"]["missing_anchor"] not in ("warn", "fail"):
        bad("ledger.missing_anchor must be 'warn' or 'fail'")
    e = p["experiments"]
    for k in ("forbidden_verdicts", "warn_verdicts"):
        if not isinstance(e[k], list) or any(v not in VERDICTS for v in e[k]):
            bad(f"experiments.{k} must be a list of {VERDICTS}")
    if not isinstance(e["expect"], dict) or any(
            not isinstance(v, list) or not v or any(x not in VERDICTS for x in v) for v in e["expect"].values()):
        bad("experiments.expect must map experiment ids to non-empty lists of verdicts")
    r = p["rollbacks"]
    for k in ("max_count", "max_latency_us"):
        if r[k] is not None and (isinstance(r[k], bool) or not isinstance(r[k], (int, float)) or r[k] < 0):
            bad(f"rollbacks.{k} must be null or a number >= 0")
    if not isinstance(r["ignore_apps"], list) or not all(isinstance(a, str) for a in r["ignore_apps"]):
        bad("rollbacks.ignore_apps must be a list of application names")
    if not isinstance(r["require_benchmark_ok"], bool):
        bad("rollbacks.require_benchmark_ok must be true or false")
    s = p["scenarios"]
    if s["inconclusive"] not in ("warn", "fail", "pass"):
        bad("scenarios.inconclusive must be 'warn', 'fail' or 'pass'")
    if not isinstance(s["required"], list) or not all(isinstance(x, str) for x in s["required"]):
        bad("scenarios.required must be a list of scenario ids")


# ------------------------------------------------------------------ helpers --
class Gate:
    def __init__(self, d: str, policy: dict):
        self.dir = d
        self.policy = policy
        self.findings: list[Finding] = []
        self.kind = "unknown"
        self.platform: str | list | None = None
        self.experiments: list[dict] = []
        self.scenarios: list[dict] = []
        self.rollbacks: dict = {}

    def add(self, rule, level, message, file=None, line=None, invalid=False):
        self.findings.append(Finding(rule, level, message, file, line, invalid))

    def path(self, rel: str) -> str:
        return os.path.join(self.dir, rel)

    def read_lines(self, rel: str) -> list[str] | None:
        try:
            with open(self.path(rel), encoding="utf-8") as f:
                return f.read().splitlines()
        except (OSError, UnicodeDecodeError):
            return None

    @property
    def exit_code(self) -> int:
        if any(f.invalid for f in self.findings):
            return 2
        return 1 if any(f.level == "error" for f in self.findings) else 0

    @property
    def result(self) -> str:
        return {0: "PASS", 1: "FAIL", 2: "INVALID"}[self.exit_code]

    # --------------------------------------------------------- ledgers --
    def check_ledger(self, rel_dir: str, lines: list[str], anchor_obj: dict | None,
                     anchor_file: str) -> tuple[bool, dict]:
        """Hash chain (TG002) and anchor (TG003) of one ledger. Returns (chain ok, verify result)."""
        ev_rel = os.path.join(rel_dir, "events.jsonl") if rel_dir else "events.jsonl"
        r = ledger.verify(lines)
        if not r["ok"]:
            self.add("TG002", "error", f"{ev_rel}: hash chain broken at line {r.get('line')}: {r.get('error')}",
                     ev_rel, r.get("line"), invalid=True)
            return False, r
        self.add("TG002", "pass", f"{ev_rel}: {r['events']} events, {r['chains']} chain(s), head {r['head'][:16]}…",
                 ev_rel, len(lines))
        anc = (anchor_obj or {}).get("ledger") or {}
        if not anc.get("head"):
            lvl = "error" if self.policy["ledger"]["missing_anchor"] == "fail" else "warning"
            self.add("TG003", lvl, f"{ev_rel}: no {{seq, head}} anchor from twigd ({anchor_file} missing or has "
                                   "none): a truncated tail would not be detected", ev_rel)
            return True, r
        hit = None
        for i, raw in enumerate(lines, 1):
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            if o.get("seq") == anc.get("seq") and o.get("h") == anc["head"]:
                hit = i
                break
        if hit is None:
            self.add("TG003", "error", f"{ev_rel}: twigd reported head seq {anc.get('seq')} "
                                       f"{str(anc['head'])[:16]}… but no ledger line has it: the log was "
                                       "truncated, replaced or rewritten", anchor_file, 1, invalid=True)
        else:
            self.add("TG003", "pass", f"{ev_rel}: anchored at seq {anc.get('seq')} (line {hit})", ev_rel, hit)
        r["anchored"] = hit is not None
        r["anchor"] = anc
        return True, r

    def check_required_platform(self, platform: str | list, file: str | None, line: int | None) -> None:
        req = self.policy["require_platform"]
        plats = platform if isinstance(platform, list) else [platform]
        if req == "any":
            self.add("TG006", "pass", f"no platform required; the ledger says {', '.join(plats)}", file, line)
        elif all(p == req for p in plats):
            self.add("TG006", "pass", f"required platform {req}: the ledger says {req}", file, line)
        else:
            why = " (linux-sim is the Linux emulation of QNX IPC: a SIMULATION, never QNX evidence)" \
                if req == "qnx" and "linux-sim" in plats else ""
            self.add("TG006", "error", f"required platform {req}, but twigd's ledger says {', '.join(plats)}{why}",
                     file, line)

    def check_rollbacks(self, sources: list[tuple[str, list[dict]]]) -> None:
        """TG009 from rollback_applied events. sources: (events.jsonl rel path, parsed events)."""
        rp = self.policy["rollbacks"]
        ignore = set(rp["ignore_apps"])
        applied = [(rel, i, e) for rel, evs in sources for i, e in enumerate(evs, 1)
                   if e.get("ev") == "rollback_applied" and e.get("app") not in ignore]
        lat = [(e.get("latency_us"), rel, i) for rel, i, e in applied if isinstance(e.get("latency_us"), (int, float))]
        worst = max(lat, default=None)
        self.rollbacks = {"count": len(applied), "max_latency_us": worst[0] if worst else None,
                          "ignored_apps": sorted(ignore)}
        what = f"{len(applied)} rollback(s) applied" + (f" (not counting {', '.join(sorted(ignore))})" if ignore else "") \
            + (f", max latency {worst[0]} µs" if worst else "")
        bad = False
        if rp["max_count"] is not None and len(applied) > rp["max_count"]:
            rel, i, _ = applied[int(rp["max_count"])]           # the first rollback over the limit
            self.add("TG009", "error", f"{what}: more than the policy's max_count {rp['max_count']}", rel, i)
            bad = True
        if rp["max_latency_us"] is not None:
            for v, rel, i in lat:
                if v > rp["max_latency_us"]:
                    self.add("TG009", "error", f"rollback applied after {v} µs, above the policy's max_latency_us "
                                               f"{rp['max_latency_us']}", rel, i)
                    bad = True
        if not bad:
            self.add("TG009", "pass", what, worst[1] if worst else None, worst[2] if worst else None)


def _parse(lines: list[str]) -> list[dict]:
    out = []
    for raw in lines:
        try:
            out.append(json.loads(raw))
        except ValueError:
            out.append({})
    return out


def _last_json(lines: list[str] | None) -> dict | None:
    for raw in reversed(lines or []):
        if raw.startswith("{"):
            try:
                return json.loads(raw)
            except ValueError:
                return None
    return None


def _ledger_platform(evs: list[dict]) -> tuple[str, int | None]:
    """The platform twigd wrote into its ledger, by capsule.py's rule. Every
    twigd_start must agree; returns (platform, line of the first twigd_start)."""
    root = next((e for e in evs if e.get("ev") == "ledger"), {})
    starts = [(i, e) for i, e in enumerate(evs, 1) if e.get("ev") == "twigd_start"]
    plats = {CLASS_TO_PLATFORM[capsule._classify(root, s)] for _, s in starts} or \
        {CLASS_TO_PLATFORM[capsule._classify(root, None)]}
    if len(plats) > 1:
        return "mixed:" + ",".join(sorted(plats)), starts[0][0] if starts else None
    return plats.pop(), starts[0][0] if starts else (1 if root else None)


def _find_line(lines: list[str], needle: str) -> int | None:
    return next((i for i, raw in enumerate(lines, 1) if needle in raw), None)


# -------------------------------------------------------- evidence package --
def gate_evidence(g: Gate) -> None:
    g.kind = "evidence"
    lines = g.read_lines("events.jsonl")
    prov_lines = g.read_lines("provenance.txt")
    if lines is None:
        g.add("TG001", "error", "events.jsonl is missing or unreadable", "events.jsonl", invalid=True)
    if prov_lines is None:
        g.add("TG001", "error", "provenance.txt is missing or unreadable", "provenance.txt", invalid=True)
    if lines is None or prov_lines is None:
        return
    g.add("TG001", "pass", f"events.jsonl ({len(lines)} lines) and provenance.txt are readable", "events.jsonl")
    ok, lv = g.check_ledger("", lines, _last_json(g.read_lines("final_status.json")), "final_status.json")
    if not ok:
        return                                    # nothing recomputed from a broken chain means anything
    evs = _parse(lines)

    stored = g.read_lines("ledger.json")
    if stored is not None:
        try:
            sl = json.loads("\n".join(stored))
            if not isinstance(sl, dict):
                raise ValueError("not an object")
            diff = [k for k in ("events", "chains", "head") if sl.get(k) != lv.get(k)]
            if sl.get("ok") is not True:
                diff.append("ok")
            if "anchored" in lv and sl.get("anchored") is not None and sl.get("anchored") != lv["anchored"]:
                diff.append("anchored")
            if diff:
                g.add("TG004", "error", f"ledger.json disagrees with the recomputation on {', '.join(diff)}",
                      "ledger.json", 1, invalid=True)
            else:
                g.add("TG004", "pass", "ledger.json agrees with the recomputed chain", "ledger.json", 1)
        except ValueError:
            g.add("TG001", "error", "ledger.json does not parse", "ledger.json", 1, invalid=True)

    # platform: the ledger's word, not the package's
    plat, pline = _ledger_platform(evs)
    g.platform = plat
    decl = capsule._read_declared(g.dir)[0].get("platform")
    declared_line = _find_line(prov_lines, "platform=")
    raw_decl = next((ln.partition("=")[2] for ln in prov_lines if ln.startswith("platform=")), None)
    sim_note = any(ln.startswith("NOTE=SIMULATION") for ln in prov_lines)
    problems = []
    if plat.startswith("mixed:"):
        problems.append((f"the ledger holds twigd starts from different platforms ({plat[6:]})", "events.jsonl", pline))
    if raw_decl is not None and raw_decl != plat:
        problems.append((f"provenance.txt says platform={raw_decl} but the ledger says {plat}", "provenance.txt",
                         declared_line))
    if decl == "qnx" and sim_note:
        problems.append(("provenance.txt says platform=qnx and also NOTE=SIMULATION", "provenance.txt",
                         _find_line(prov_lines, "NOTE=SIMULATION")))
    if plat == "linux-sim" and not sim_note:
        problems.append(("the ledger says linux-sim but provenance.txt has no NOTE=SIMULATION label", "provenance.txt",
                         declared_line))
    tb_lines = g.read_lines("twigbench.json")
    tb = None
    if tb_lines is not None:
        try:
            tb = json.loads("\n".join(tb_lines))
            if not isinstance(tb, dict):
                raise ValueError("not an object")
        except ValueError:
            tb = None
            g.add("TG001", "error", "twigbench.json does not parse", "twigbench.json", 1, invalid=True)
        if tb and tb.get("platform") not in (None, plat):
            problems.append((f"twigbench.json says platform {tb.get('platform')} but the ledger says {plat}",
                             "twigbench.json", _find_line(tb_lines, '"platform"')))
    if problems:
        for msg, file, line in problems:
            g.add("TG005", "error", f"{msg}: contradictory evidence (a simulation relabelled as QNX is refused)",
                  file, line or 1, invalid=True)
    elif raw_decl is None:
        g.add("TG005", "warning", f"provenance.txt declares no platform; the ledger says {plat}", "provenance.txt", 1)
    elif plat in ("unknown", "test-double"):
        g.add("TG005", "warning", f"the ledger's platform is {plat}: not measured on QNX or linux-sim",
              "events.jsonl", pline)
    else:
        g.add("TG005", "pass", f"provenance.txt and the ledger agree: {plat}"
              + (" (labelled SIMULATION)" if sim_note else ""), "events.jsonl", pline)
    g.check_required_platform(plat, "events.jsonl", pline)

    # experiments: recomputed with the analyser behind report.md and report.html
    try:
        s = ta.summarise(g.path("events.jsonl"))
    except (SystemExit, ValueError, KeyError, TypeError) as e:
        g.add("TG001", "error", f"the analyser could not read events.jsonl: {e}", "events.jsonl", invalid=True)
        return
    where = {}
    for i, e in enumerate(evs, 1):
        if e.get("ev") in ("exp_start", "exp_end") and e.get("id"):
            where[(e["ev"], e["id"])] = i
    claims = _stored_verdicts(g)
    pol = g.policy["experiments"]
    for r in s["experiments"]:
        xid, v = r["id"], r["verdict"]
        line = where.get(("exp_end", xid)) or where.get(("exp_start", xid))
        lat = r.get("latency_p99") or {}
        row = {"id": xid, "flag": r.get("key"), "control": r.get("control_name"), "treatment": r.get("treatment_name"),
               "pairs": r["pairs"], "state": r["state"], "trips": r["trips"],
               "p": (r.get("metric") or {}).get("p"), "p_noninferior": lat.get("p_noninferior"),
               "verdict": v, "stored": {}, "line": line}
        g.experiments.append(row)
        unsafe = _not_shippable_because(r)
        if v == "SHIP_TREATMENT" and unsafe:
            g.add("TG007", "error", f"{xid}: the analyser says SHIP_TREATMENT but {unsafe}", "events.jsonl", line)
        for src, (cv, cl) in ((k, c[xid]) for k, c in claims.items() if xid in c):
            row["stored"][src] = cv
            if cv == v:
                continue
            if cv == "SHIP_TREATMENT" and unsafe:
                g.add("TG007", "error", f"{xid}: {src} marks it SHIP_TREATMENT but {unsafe} "
                                        f"(recomputed: {v})", src, cl, invalid=True)
            else:
                g.add("TG004", "error", f"{xid}: {src} says {cv}, the recomputation from the ledger says {v}",
                      src, cl, invalid=True)
        for src, c in claims.items():
            if xid not in c:
                g.add("TG004", "warning", f"{xid}: not listed in {src}", src, 1)
        what = f"{xid} ({row['control']} → {row['treatment']}): {v}" + \
            (f" ({unsafe.split('; ')[0]}: not shippable)" if unsafe and v != "SHIP_TREATMENT" else "")
        if v in pol["expect"].get(xid, []) or (xid not in pol["expect"] and v not in pol["forbidden_verdicts"]
                                                and v not in pol["warn_verdicts"]):
            g.add("TG008", "pass", what, "events.jsonl", line)
        elif xid in pol["expect"]:
            g.add("TG008", "error", f"{xid}: verdict {v}, the policy expects {' or '.join(pol['expect'][xid])}",
                  "events.jsonl", line)
        elif v in pol["forbidden_verdicts"]:
            g.add("TG008", "error", f"{xid}: verdict {v} is forbidden by the policy", "events.jsonl", line)
        else:
            g.add("TG008", "warning", what, "events.jsonl", line)
        if v == "SHIP_TREATMENT" and plat != "qnx":
            g.add("TG012", "warning", f"{xid}: SHIP_TREATMENT measured on {plat}: its p99 latency proof says "
                                      "nothing about QNX", "events.jsonl", line)
    for src, c in claims.items():
        n = len(c)
        if n and not any(f.file == src and f.level == "error" for f in g.findings):
            g.add("TG004", "pass", f"{src}: its {n} verdict(s) agree with the recomputation", src, 1)
    for xid in pol["expect"]:
        if xid not in {r["id"] for r in s["experiments"]}:
            g.add("TG008", "error", f"{xid}: the policy expects this experiment, the ledger has none",
                  "events.jsonl", 1)
    for src, c in claims.items():
        for xid, (cv, cl) in c.items():
            if xid not in {r["id"] for r in s["experiments"]}:
                g.add("TG004", "error", f"{xid}: {src} reports {cv} for an experiment the ledger does not have",
                      src, cl, invalid=True)
    if not s["experiments"]:
        g.add("TG008", "pass", "no experiments in this ledger", "events.jsonl")

    g.check_rollbacks([("events.jsonl", evs)])

    # the on-target rollback benchmark (twigbench.json is not hash-chained: cross-checked against the ledger)
    if tb is not None:
        rb = tb.get("rollback") or {}
        in_ledger = sum(1 for e in evs if e.get("ev") == "rollback_applied" and e.get("app") == "twigbench")
        tline = _find_line(tb_lines, '"rollback"')
        if isinstance(rb.get("ok"), int) and rb["ok"] > in_ledger:
            g.add("TG004", "error", f"twigbench.json claims {rb['ok']} successful rollbacks, the ledger records "
                                    f"{in_ledger}", "twigbench.json", tline, invalid=True)
        good = bool(rb.get("trials")) and rb.get("ok") == rb.get("trials") and not rb.get("failed")
        msg = f"{rb.get('ok')}/{rb.get('trials')} timed rollbacks succeeded, {rb.get('failed')} failed " \
              f"({in_ledger} in the ledger)"
        if good:
            g.add("TG010", "pass", msg, "twigbench.json", tline)
        elif g.policy["rollbacks"]["require_benchmark_ok"]:
            g.add("TG010", "error", msg, "twigbench.json", tline)
        else:
            g.add("TG010", "warning", msg, "twigbench.json", tline)


def _not_shippable_because(r: dict) -> str:
    """Why an analysed experiment must not be SHIP_TREATMENT ('' if nothing
    forbids it). The conditions are twig_analyze.verdict's own."""
    why = []
    if r.get("trips"):
        why.append(f"the treatment tripped the guardrail ({r['trips']} trip(s))")
    if r.get("state") == "aborted":
        why.append("the experiment was aborted")
    m = r.get("metric")
    if not m or not m.get("p", 1) < ta.ALPHA:
        why.append("no significant improvement")
    lat = r.get("latency_p99")
    if not lat or not lat.get("p_noninferior", 1) < ta.ALPHA:
        why.append("its p99 latency is not proven within the margin")
    return "; ".join(why)


_MD_ROW = re.compile(r"^\| (\S+) \|.*\*\*([A-Z_]+)\*\* \|$")          # scripts/judge.py reads report.md the same way
_HTML_ROW = re.compile(r"<tr><td>([^<]*)</td>(?:(?!</tr>).)*?<td class='v ([A-Z_]+)'>")


def _stored_verdicts(g: Gate) -> dict[str, dict[str, tuple[str, int]]]:
    out: dict[str, dict[str, tuple[str, int]]] = {}
    md = g.read_lines("report.md")
    if md is not None:
        out["report.md"] = {m.group(1): (m.group(2), i) for i, ln in enumerate(md, 1) if (m := _MD_ROW.match(ln))}
    page = g.read_lines("report.html")
    if page is not None:
        rows: dict[str, tuple[str, int]] = {}
        for i, ln in enumerate(page, 1):
            for m in _HTML_ROW.finditer(ln):
                rows[html.unescape(m.group(1))] = (m.group(2), i)
        out["report.html"] = rows
    return out


# -------------------------------------------------------------- TwigBench --
def gate_twigbench(g: Gate) -> None:
    g.kind = "twigbench"
    sl = g.read_lines("summary.json")
    try:
        summary = json.loads("\n".join(sl or []))
        if not isinstance(summary, dict) or not isinstance(summary.get("verdicts"), dict):
            raise ValueError("no 'verdicts' object")
    except ValueError as e:
        g.add("TG001", "error", f"summary.json is not a TwigBench summary: {e}", "summary.json", 1, invalid=True)
        return
    sids = list(summary["verdicts"])
    g.add("TG001", "pass", f"summary.json lists {len(sids)} scenario(s): {' '.join(sids)}", "summary.json", 1)
    stored_rows = {v.get("scenario"): v for v in summary.get("scenarios") or [] if isinstance(v, dict)}
    plats, sources = [], []
    pol = g.policy["scenarios"]
    for sid in sids:
        d = os.path.join(g.dir, sid)
        ev_rel = f"{sid}/events.jsonl"
        sline = _find_line(sl, f'"{sid}": "') or 1
        if sid not in SCENARIOS:
            g.add("TG001", "error", f"scenario {sid} is not a TwigBench scenario (twig/scenarios.py)",
                  "summary.json", sline, invalid=True)
            continue
        lines = g.read_lines(ev_rel)
        if lines is None:
            g.add("TG001", "error", f"{ev_rel} is missing or unreadable", ev_rel, invalid=True)
            continue
        ok, _ = g.check_ledger(sid, lines, _last_json(g.read_lines(f"{sid}/final_status.json")),
                               f"{sid}/final_status.json")
        if not ok:
            continue
        try:
            v = bench.judge(SCENARIOS[sid], bench.collect(pathlib.Path(d)))
        except (OSError, ValueError, UnicodeDecodeError) as e:
            g.add("TG001", "error", f"{sid}: evidence unreadable: {e}", ev_rel, invalid=True)
            continue
        evs = _parse(lines)
        sources.append((ev_rel, evs))
        plat, pline = _ledger_platform(evs)
        plats.append(plat)
        if plat.startswith("mixed:"):
            g.add("TG005", "error", f"{sid}: twigd starts from different platforms in one ledger ({plat[6:]})",
                  ev_rel, pline, invalid=True)
        verdict = v["verdict"]
        row = {"scenario": sid, "title": v["title"], "verdict": verdict, "platform": plat,
               "stored": summary["verdicts"][sid],
               "criteria": [{"criterion": c["criterion"], "ok": c["ok"]} for c in v["criteria"]]}
        g.scenarios.append(row)
        # stored claims: summary.json (verdicts and scenarios[]) and <sid>/verdict.json
        claims = [("summary.json", sline, summary["verdicts"][sid], None)]
        if sid in stored_rows:
            claims.append(("summary.json", sline, stored_rows[sid].get("verdict"), stored_rows[sid].get("platform")))
        vj = g.read_lines(f"{sid}/verdict.json")
        if vj is not None:
            try:
                vd = json.loads("\n".join(vj))
                claims.append((f"{sid}/verdict.json", _find_line(vj, '"verdict"') or 1, vd.get("verdict"),
                               vd.get("platform")))
            except ValueError:
                g.add("TG001", "error", f"{sid}/verdict.json does not parse", f"{sid}/verdict.json", 1, invalid=True)
        agree = True
        for src, ln, cv, cp in claims:
            if cv != verdict:
                g.add("TG004", "error", f"{sid}: {src} says {cv}, its criteria recomputed from the evidence say "
                                        f"{verdict}", src, ln, invalid=True)
                agree = False
            if cp is not None and cp != plat:
                g.add("TG005", "error", f"{sid}: {src} says platform {cp} but the ledger says {plat}: "
                                        "a simulation relabelled as QNX is refused", src, ln, invalid=True)
                agree = False
        if agree:
            g.add("TG004", "pass", f"{sid}: stored verdict {verdict} matches the recomputation", ev_rel, pline)
        failed = [c["criterion"] for c in v["criteria"] if c["ok"] is False]
        unsure = [c["criterion"] for c in v["criteria"] if c["ok"] is None]
        if verdict == "FAIL":
            g.add("TG011", "error", f"{sid} {v['title']}: FAIL ({'; '.join(failed)})", ev_rel, pline)
        elif verdict == "INCONCLUSIVE" and pol["inconclusive"] != "pass":
            g.add("TG011", "error" if pol["inconclusive"] == "fail" else "warning",
                  f"{sid} {v['title']}: INCONCLUSIVE ({'; '.join(unsure)})", ev_rel, pline)
        else:
            g.add("TG011", "pass", f"{sid} {v['title']}: {verdict}", ev_rel, pline)
    for sid in pol["required"]:
        if sid not in sids:
            g.add("TG011", "error", f"scenario {sid} is required by the policy but was not run", "summary.json", 1)
    for sid in set(stored_rows) - set(sids):
        g.add("TG004", "error", f"summary.json describes scenario {sid} but lists no verdict for it",
              "summary.json", 1, invalid=True)
    if not plats:
        return
    uniq = sorted(set(plats))
    g.platform = uniq[0] if len(uniq) == 1 else uniq
    # the summary's own platform label and its SIMULATION flag
    sp = summary.get("platform")
    sp = sp if isinstance(sp, list) else [sp] if sp is not None else None
    pl = _find_line(sl, '"platform"') or 1
    if sp is not None and sorted(set(sp)) != uniq:
        g.add("TG005", "error", f"summary.json says platform {', '.join(map(str, sp))} but the ledgers say "
                                f"{', '.join(uniq)}: a simulation relabelled as QNX is refused",
              "summary.json", pl, invalid=True)
    elif "simulation" in summary and bool(summary["simulation"]) != ("linux-sim" in uniq):
        g.add("TG005", "error", f"summary.json says simulation={summary['simulation']} but the ledgers say "
                                f"{', '.join(uniq)}", "summary.json", _find_line(sl, '"simulation"') or 1, invalid=True)
    else:
        g.add("TG005", "pass", f"summary.json and every scenario ledger agree: {', '.join(uniq)}"
              + (" (SIMULATION)" if "linux-sim" in uniq else ""), "summary.json", pl)
    g.check_required_platform(g.platform, "summary.json", pl)
    g.check_rollbacks(sources)


# ------------------------------------------------------------------ run --
def run(d: str, policy: dict) -> Gate:
    g = Gate(d, policy)
    if not os.path.isdir(d):
        g.add("TG001", "error", f"{d} is not a directory", invalid=True)
    elif os.path.exists(os.path.join(d, "summary.json")):
        gate_twigbench(g)
    elif os.path.exists(os.path.join(d, "events.jsonl")):
        gate_evidence(g)
    else:
        g.add("TG001", "error", "neither an evidence package (events.jsonl) nor a TwigBench results "
                                "directory (summary.json)", invalid=True)
    return g


def to_json(g: Gate) -> dict:
    counts = {lvl: sum(f.level == lvl for f in g.findings) for lvl in ("pass", "warning", "error")}
    return {"gate": GATE, "twig": __version__, "dir": g.dir, "kind": g.kind, "result": g.result,
            "exit_code": g.exit_code, "platform": g.platform, "require_platform": g.policy["require_platform"],
            "simulation": g.platform == "linux-sim" or (isinstance(g.platform, list) and "linux-sim" in g.platform),
            "counts": counts, "invalid": sum(f.invalid for f in g.findings), "policy": g.policy,
            "experiments": g.experiments, "scenarios": g.scenarios, "rollbacks": g.rollbacks,
            "findings": [asdict(f) for f in g.findings]}


def _uri(g: Gate, rel: str | None) -> str:
    p = os.path.abspath(os.path.join(g.dir, rel) if rel else g.dir)
    cwd = os.getcwd()
    if os.path.commonpath([p, cwd]) == cwd:
        return os.path.relpath(p, cwd).replace(os.sep, "/")
    return "file://" + p.replace(os.sep, "/")


def to_sarif(g: Gate) -> dict:
    ids = list(RULES)
    rules = [{"id": i, "name": n, "shortDescription": {"text": s}, "fullDescription": {"text": h},
              "help": {"text": h}, "helpUri": "https://github.com/victrvondoom/QNX-TWIG/blob/main/docs/CI_GATE.md",
              "defaultConfiguration": {"level": "error"}}
             for i, (n, s, h) in RULES.items()]
    results = []
    for f in g.findings:
        if f.level == "pass":
            continue
        loc = {"artifactLocation": {"uri": _uri(g, f.file)}}
        if f.line and f.file:
            loc["region"] = {"startLine": int(f.line)}
        results.append({"ruleId": f.rule, "ruleIndex": ids.index(f.rule), "level": f.level,
                        "message": {"text": f.message + (" [evidence invalid]" if f.invalid else "")},
                        "locations": [{"physicalLocation": loc}],
                        "properties": {"evidenceInvalid": f.invalid}})
    return {"$schema": "https://json.schemastore.org/sarif-2.1.0.json", "version": "2.1.0",
            "runs": [{"tool": {"driver": {"name": "twig-gate", "version": __version__, "semanticVersion": "1.0.0",
                                          "informationUri": "https://github.com/victrvondoom/QNX-TWIG",
                                          "rules": rules}},
                      "invocations": [{"executionSuccessful": g.exit_code != 2, "exitCode": g.exit_code}],
                      "results": results,
                      "properties": {"result": g.result, "kind": g.kind, "platform": g.platform,
                                     "requirePlatform": g.policy["require_platform"]}}]}


def to_junit(g: Gate) -> str:
    fails = sum(f.level == "error" and not f.invalid for f in g.findings)
    errs = sum(f.invalid for f in g.findings)
    suites = ET.Element("testsuites", name="twig-gate", tests=str(len(g.findings)), failures=str(fails),
                        errors=str(errs))
    suite = ET.SubElement(suites, "testsuite", name=f"twig-gate {g.dir}", tests=str(len(g.findings)),
                          failures=str(fails), errors=str(errs),
                          skipped="0")
    props = ET.SubElement(suite, "properties")
    for k, v in (("result", g.result), ("kind", g.kind), ("platform", json.dumps(g.platform)),
                 ("require_platform", g.policy["require_platform"])):
        ET.SubElement(props, "property", name=k, value=str(v))
    for n, f in enumerate(g.findings, 1):
        where = f"{f.file}:{f.line}" if f.file and f.line else (f.file or g.dir)
        tc = ET.SubElement(suite, "testcase", classname=f"twig.gate.{f.rule}.{RULES[f.rule][0]}",
                           name=f"{n:03d} {f.message[:160]}", file=f.file or g.dir)
        if f.file and f.line:
            tc.set("line", str(f.line))
        if f.invalid:
            ET.SubElement(tc, "error", type=f.rule, message=f.message).text = f"{where}: {f.message}"
        elif f.level == "error":
            ET.SubElement(tc, "failure", type=f.rule, message=f.message).text = f"{where}: {f.message}"
        elif f.level == "warning":
            ET.SubElement(tc, "system-out").text = f"WARNING {where}: {f.message}"
    ET.indent(suites)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suites, encoding="unicode") + "\n"


MARK = {"pass": "✔ pass   ", "warning": "! warning", "error": "✘ error  "}


def to_markdown(g: Gate) -> str:
    plat = ", ".join(g.platform) if isinstance(g.platform, list) else g.platform or "not determined"
    sim = " **SIMULATION** (linux-sim: not QNX evidence)." if "linux-sim" in (plat or "") else ""
    head = {0: "PASS", 1: "FAIL: policy violation", 2: "INVALID: evidence refused"}[g.exit_code]
    out = [f"## TWIG gate: {head}", "",
           f"`{g.dir}` ({g.kind}); platform per twigd's ledger: **{plat}**; required: "
           f"**{g.policy['require_platform']}**; exit {g.exit_code}.{sim}", ""]
    if g.experiments:
        out += ["| experiment | C → T | pairs | trips | verdict (recomputed) | stored |", "|---|---|---|---|---|---|"]
        for r in g.experiments:
            st = ", ".join(f"{k}: {v}" for k, v in r["stored"].items()) or "–"
            out.append(f"| {r['id']} | {r['control']} → {r['treatment']} | {r['pairs']} | {r['trips']} | "
                       f"**{r['verdict']}** | {st} |")
        out.append("")
    if g.scenarios:
        out += ["| scenario | verdict (recomputed) | stored | platform |", "|---|---|---|---|"]
        for r in g.scenarios:
            out.append(f"| {r['scenario']} {r['title']} | **{r['verdict']}** | {r['stored']} | {r['platform']} |")
        out.append("")
    out += ["| | rule | finding | where |", "|---|---|---|---|"]
    order = sorted(g.findings, key=lambda f: ({"error": 0, "warning": 1, "pass": 2}[f.level], f.rule))
    for f in order:
        where = f"`{f.file}:{f.line}`" if f.file and f.line else (f"`{f.file}`" if f.file else "")
        msg = f.message.replace("|", "\\|") + (" **(evidence invalid)**" if f.invalid else "")
        out.append(f"| {MARK[f.level].strip()} | {f.rule} {RULES[f.rule][0]} | {msg} | {where} |")
    out += ["", "Exit 0 pass · 1 policy violation · 2 evidence invalid, tampered or unreadable. "
                "Recomputed from the evidence; see docs/CI_GATE.md for what is and is not verified.", ""]
    return "\n".join(out)


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="twig gate", description=__doc__.split("\n")[0],
                                 epilog="Exit status: 0 pass, 1 policy violation, 2 evidence invalid, tampered "
                                        "or unreadable. docs/CI_GATE.md has the policy fields and the rules.")
    ap.add_argument("dir", help="evidence package (scripts/evidence.sh) or TwigBench results directory")
    ap.add_argument("--policy", help="policy JSON (defaults in docs/CI_GATE.md)")
    ap.add_argument("--require-platform", choices=PLATFORMS, help="overrides the policy's require_platform")
    ap.add_argument("--sarif", help="write SARIF 2.1.0 here")
    ap.add_argument("--junit", help="write JUnit XML here")
    ap.add_argument("--json", help="write the full result as JSON here")
    ap.add_argument("--markdown", help="write a Markdown summary here (e.g. $GITHUB_STEP_SUMMARY)")
    ap.add_argument("-q", "--quiet", action="store_true", help="print only problems and the result")
    o = ap.parse_args(argv)
    try:
        policy = load_policy(o.policy)
    except PolicyError as e:
        print(f"twig gate: {e}", file=sys.stderr)
        return 2
    if o.require_platform:
        policy["require_platform"] = o.require_platform
    g = run(o.dir, policy)
    if o.sarif:
        _write(o.sarif, json.dumps(to_sarif(g), indent=1) + "\n")
    if o.junit:
        _write(o.junit, to_junit(g))
    if o.json:
        _write(o.json, json.dumps(to_json(g), indent=1, default=str) + "\n")
    if o.markdown:
        _write(o.markdown, to_markdown(g))
    for f in g.findings:
        if o.quiet and f.level == "pass":
            continue
        where = f"{f.file}:{f.line}" if f.file and f.line else (f.file or "")
        print(f"{MARK[f.level]}  {f.rule} {RULES[f.rule][0]:<24} {f.message}" + (f"  [{where}]" if where else ""))
    plat = ", ".join(g.platform) if isinstance(g.platform, list) else g.platform or "not determined"
    print(f"twig gate: {g.result} (exit {g.exit_code}) {g.kind} {o.dir}: platform {plat} per twigd's ledger, "
          f"required {policy['require_platform']}")
    return g.exit_code
