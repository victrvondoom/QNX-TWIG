"""AI SRE for a QNX target: turn twigd's event log into incidents with a
root-cause hypothesis, the evidence lines that support it, and next actions.

The diagnosis is rule-based and deterministic (same log, same answer). An
LLM may narrate it, in any language, but must cite the evidence line numbers
the rules found; narration cannot add or remove incidents."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

from . import kb, ledger
from .llm import LLM


@dataclass
class Incident:
    kind: str
    severity: str           # critical | major | minor
    app: str
    title: str
    cause: str
    actions: list[str]
    lines: list[int] = field(default_factory=list)
    data: dict = field(default_factory=dict)


def _events(path: str) -> list[tuple[int, dict]]:
    out = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if line:
                try:
                    out.append((i, json.loads(line)))
                except ValueError:
                    out.append((i, {"ev": "unparseable"}))
    return out


def _names(evs) -> dict:
    """(key, value) -> variant name, from exp_start events."""
    n = {}
    for _, e in evs:
        if e.get("ev") == "exp_start":
            n[(e["key"], e.get("control"))] = e.get("control_name", e.get("control"))
            n[(e["key"], e.get("treatment"))] = e.get("treatment_name", e.get("treatment"))
    return n


def diagnose(path: str) -> dict:
    evs = _events(path)
    names = _names(evs)
    nm = lambda k, v: names.get((k, v), v)  # noqa: E731
    inc: list[Incident] = []
    tails: dict[str, tuple[int, dict]] = {}
    budgets: dict[str, int] = {}
    exp_running = None
    starts = 0
    for ln, e in evs:
        k = e.get("ev")
        if k == "client" and e.get("state") == "up":
            budgets[e["app"]] = e.get("budget_ns", 0)
        elif k == "exp_start":
            exp_running = e
        elif k == "exp_end":
            exp_running = None
        elif k == "tail":
            tails[e["app"]] = (ln, e)
        elif k == "rollback":
            t = tails.get(e["app"])
            pred = e.get("mode") == "predictive"
            cause = (f"variant {e['key']}={nm(e['key'], e['from'])} drove the worst-case cycle time "
                     f"over the {budgets.get(e['app'], 0) / 1000:.0f} µs budget")
            if pred and t:
                te = t[1]
                cause += (f"; the tail model predicted it before a miss (P(window max > budget) ≥ "
                          f"{te['p_exceed_lo']:.1e}; extrapolated 1e-9 quantile {te['pwcet_1e9_ns'] / 1000:.0f} µs, not a bound)")
            elif e.get("window_misses"):
                cause += f"; {e['window_misses']} misses in a {e['window_cycles']}-cycle window"
            lines = [ln] + ([t[0]] if pred and t else [])
            inc.append(Incident("guardrail_rollback", "major", e["app"],
                                f"{e['key']}: {nm(e['key'], e['from'])} rolled back to {nm(e['key'], e['to'])}",
                                cause,
                                [f"keep {e['key']}={nm(e['key'], e['from'])} latched until the variant is fixed",
                                 f"profile {nm(e['key'], e['from'])} on target (twigbench -X) before 'twigctl clear {e['key']}'",
                                 "check CPU load from other processes at that time (pidin, tracelogger)"],
                                lines, {"mode": e.get("mode", "reactive"), "handler_prio": e.get("handler_prio")}))
        elif k == "rollback_applied" and inc and inc[-1].kind == "guardrail_rollback":
            inc[-1].lines.append(ln)
            inc[-1].data.update(latency_us=e.get("latency_us"), before_first_miss=bool(e.get("before_first_miss")))
        elif k == "baseline_breach":
            inc.append(Incident("baseline_breach", "critical", e["app"],
                                f"{e['app']} misses deadlines with no experiment change",
                                "the safe defaults themselves overrun: the budget, the period or the load is wrong, "
                                "not a variant (no flag change preceded it)",
                                ["raise the loop priority or the budget, or reduce load",
                                 "do not start experiments on this app until the baseline is clean"],
                                [ln], {"misses": e.get("misses"), "running_experiment": bool(exp_running)}))
        elif k in ("drop", "torn"):
            inc.append(Incident("telemetry_loss", "minor", e.get("app", "?"),
                                f"{e.get('app')}: telemetry {k}",
                                "twigd could not drain the window ring fast enough (twigd priority below the "
                                "client, or the host was starved)" if k == "drop" else
                                "a window was overwritten while being read",
                                ["run twigd at or above the client's priority", "enlarge window_cycles"],
                                [ln], {"lost": e.get("lost")}))
        elif k == "client" and e.get("state") == "down":
            inc.append(Incident("client_exit", "critical" if exp_running else "minor", e["app"],
                                f"{e['app']} (pid {e.get('pid')}) disconnected",
                                "the process exited or crashed" + (" during an experiment" if exp_running else ""),
                                ["check the app's exit status and core file (dumper)",
                                 "if during an experiment, the experiment's data up to now is still valid"],
                                [ln]))
        elif k == "twigd_start" and starts == 0:
            starts = 1
        elif k in ("twigd_stop", "twigd_start"):
            inc.append(Incident("supervisor_restart", "major", "twigd", "twigd stopped or restarted",
                                "clients fell back to their safe defaults while twigd was away (by design)",
                                ["check why twigd stopped (slogger2, dumper)", "rerun any experiment it interrupted"],
                                [ln]))
        elif k in ("pulse_rejected", "register_rejected"):
            inc.append(Incident("protocol_reject", "minor", "twigd", f"twigd rejected a {k.split('_')[0]}",
                                e.get("reason", "a pulse arrived from a connection that is not a registered client"),
                                ["check that only libtwig clients talk to twigd"], [ln]))
    v = None
    if any(isinstance(e.get("h"), str) for _, e in evs):
        with open(path, encoding="utf-8") as f:
            v = ledger.verify(f)
    if v is not None and not v["ok"]:
        inc.insert(0, Incident("evidence_tampered", "critical", "ledger", "event log fails hash-chain verification",
                               v["error"], ["do not trust this log; fetch it again from the target"],
                               [v["line"]] if v.get("line") else []))
    order = {"critical": 0, "major": 1, "minor": 2}
    inc.sort(key=lambda i: (order[i.severity], i.lines[:1]))
    return {"events": len(evs), "ledger": v, "incidents": [asdict(i) for i in inc],
            "summary": {s: sum(1 for i in inc if i.severity == s) for s in order}}


SYSTEM = ("You are an SRE for QNX real-time systems. Narrate the incidents below for an on-call engineer. "
          "Do not invent incidents, causes or numbers. Cite evidence as [L<line>] using only the given line "
          "numbers, and QNX notes as [<note id>] only from the given notes. Be brief.")


def narrate(report: dict, llm: LLM, lang: str | None = None, index: kb.Index | None = None) -> dict:
    idx = index or kb.default_index()
    q = " ".join(i["title"] + " " + i["cause"] for i in report["incidents"][:6]) or "deadline guardrail"
    ctx, used = idx.context(q, k=3)
    user = (f"Incidents (JSON):\n{json.dumps(report['incidents'], ensure_ascii=False)[:6000]}\n\n"
            f"QNX notes:\n{ctx}\n\n" + (f"Write the answer in {lang}." if lang else ""))
    text = llm.complete(SYSTEM, user)
    allowed = {ln for i in report["incidents"] for ln in i["lines"]}
    cited = {int(x) for x in re.findall(r"\[L(\d+)\]", text)}
    notes = {c.id for c in used}
    bad_notes = [x for x in re.findall(r"\[([a-z0-9][a-z0-9_-]+)\]", text) if not x.startswith("L") and x not in notes]
    return {"text": text, "invalid_line_citations": sorted(cited - allowed), "invalid_note_citations": bad_notes}
