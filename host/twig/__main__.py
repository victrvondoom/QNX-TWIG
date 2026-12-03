"""twig — host CLI for QNX-Twig.

  python3 -m twig [--target user@qnx | --local] COMMAND ...

Target control (via on-target twigctl):
  flags | clients | status | abort | clear KEY | set KEY VALUE
  config guard_misses|tick_ms VALUE | start KEY CONTROL TREATMENT [k=v ...]
  fetch [--remote PATH] [--out FILE]          copy events.jsonl from the target
AI (Sarvam or any OpenAI-compatible endpoint; see twig/llm.py):
  plan "REQUEST" [--rules] [--start]           NL -> spec, negotiated with twigd
  ask "QUESTION"                               grounded QNX Q&A with citations
Fleet:
  flagsmith-sync [--identity DEVICE] [--dry-run] [--report-refusals]
Results:
  analyze EVENTS [--follow] [--markdown] [--alpha A] [--margin M]
  report EVENTS [-o report.html] [--explain]
  verify EVENTS [--head H]                     check the SHA-256 hash-chained ledger
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from . import agents, kb
from .flagsmith import Flagsmith, FlagsmithError, sync
from .llm import ChatLLM, LLMError
from .target import Spec, Target, TwigError, local_runner, ssh_runner


def _out(obj) -> None:
    print(json.dumps(obj, indent=2, default=lambda o: o.__dict__))


def _target(a) -> Target:
    if a.local:
        return Target(local_runner(), a.bindir)
    host = a.target or os.environ.get("TWIG_TARGET")
    if not host:
        sys.exit("twig: set --target user@host (or TWIG_TARGET), or use --local on the QNX target")
    return Target(ssh_runner(host), a.bindir)


def _spec(argv: list[str]) -> Spec:
    if len(argv) < 3:
        sys.exit("twig start: KEY CONTROL TREATMENT [id=.. block_ms=.. blocks=.. washout=.. guard=.. seed=..]")
    d = {"key": argv[0], "control": argv[1], "treatment": argv[2]}
    for kv in argv[3:]:
        k, _, v = kv.partition("=")
        if k not in Spec.FIELDS or not v:
            sys.exit(f"twig start: bad option {kv!r}")
        d[k] = v
    return Spec.from_dict(d)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="twig", description="QNX-Twig host CLI",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--target", help="ssh destination of the QNX target (or $TWIG_TARGET)")
    ap.add_argument("--local", action="store_true", help="run twigctl locally (on the QNX target)")
    ap.add_argument("--bindir", default=os.environ.get("TWIG_BINDIR", "/tmp/twig"))
    ap.add_argument("command")
    ap.add_argument("args", nargs=argparse.REMAINDER)
    a = ap.parse_args(argv)
    c, rest = a.command, a.args

    try:
        if c in ("flags", "clients", "status", "abort"):
            _out(getattr(_target(a), c)())
        elif c in ("clear",) and len(rest) == 1:
            _out(_target(a).clear(rest[0]))
        elif c == "set" and len(rest) == 2:
            _out(_target(a).set(*rest))
        elif c == "config" and len(rest) == 2:
            _out(_target(a).config(rest[0], int(rest[1])))
        elif c == "start":
            _out(_target(a).start(_spec(rest)))
        elif c == "fetch":
            p = argparse.ArgumentParser(prog="twig fetch")
            p.add_argument("--remote", default="/tmp/twig-events.jsonl")
            p.add_argument("--out", default="events.jsonl")
            o = p.parse_args(rest)
            host = a.target or os.environ.get("TWIG_TARGET")
            if not host:
                sys.exit("twig fetch: needs --target")
            subprocess.run(["scp", "-q", "-o", "BatchMode=yes", f"{host}:{o.remote}", o.out], check=True)
            print(o.out)
        elif c == "plan":
            p = argparse.ArgumentParser(prog="twig plan")
            p.add_argument("request")
            p.add_argument("--rules", action="store_true", help="offline rule-based planner, no LLM")
            p.add_argument("--start", action="store_true", help="start the experiment if twigd accepts it")
            p.add_argument("--rounds", type=int, default=3)
            o = p.parse_args(rest)
            t = _target(a)
            planner = agents.RulePlanner() if o.rules else agents.LLMPlanner(ChatLLM())
            res = agents.plan(o.request, t, planner, o.rounds)
            out = {"accepted": res.accepted, "spec": res.spec.args() if res.spec else None,
                   "transcript": [x.__dict__ for x in res.transcript]}
            if res.accepted and o.start:
                out["started"] = t.start(res.spec)
            _out(out)
            return 0 if res.accepted else 1
        elif c == "ask":
            q = " ".join(rest)
            if not q:
                sys.exit("twig ask: QUESTION")
            try:
                ans = agents.ask(q, ChatLLM())
                _out(ans.__dict__)
            except LLMError as e:
                hits = kb.default_index().search(q, 3)
                _out({"error": str(e), "fallback": "retrieved notes only",
                      "notes": [{"id": c.id, "title": c.title, "source": c.source, "text": c.text} for _, c in hits]})
                return 1
        elif c == "flagsmith-sync":
            p = argparse.ArgumentParser(prog="twig flagsmith-sync")
            p.add_argument("--identity")
            p.add_argument("--prefix", default="qnx_")
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--report-refusals", action="store_true")
            o = p.parse_args(rest)
            _out(sync(Flagsmith(), _target(a), o.identity, o.prefix, o.dry_run, o.report_refusals).as_dict())
        elif c == "analyze":
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
            import twig_analyze
            return twig_analyze.main(rest)
        elif c == "report":
            from . import report
            p = argparse.ArgumentParser(prog="twig report")
            p.add_argument("events")
            p.add_argument("-o", "--out", default="report.html")
            p.add_argument("--transcript", help="JSON from 'twig plan' to include")
            p.add_argument("--explain", action="store_true", help="add an LLM explanation of each verdict")
            o = p.parse_args(rest)
            tr = None
            if o.transcript:
                with open(o.transcript, encoding="utf-8") as f:
                    tr = json.load(f).get("transcript")
            page = report.render(o.events, transcript=tr)
            if o.explain:
                llm, notes = ChatLLM(), []
                for r in report.ta.summarise(o.events)["experiments"]:
                    try:
                        notes.append((r["id"], agents.explain(r, llm)))
                    except LLMError as e:
                        notes.append((r["id"], f"(explanation unavailable: {e})"))
                extra = "".join(f"<h2>{report._e(i)}: explanation</h2><div class='card'>{report._e(t)}</div>"
                                for i, t in notes)
                page = page.replace("<p class='sub'>Generated", extra + "<p class='sub'>Generated")
            with open(o.out, "w", encoding="utf-8") as f:
                f.write(page)
            print(o.out)
        elif c == "verify":
            from . import ledger
            p = argparse.ArgumentParser(prog="twig verify")
            p.add_argument("events")
            p.add_argument("--head", help="expected final h, recorded out of band")
            o = p.parse_args(rest)
            with open(o.events, encoding="utf-8") as f:
                r = ledger.verify(f, o.head)
            _out(r)
            return 0 if r["ok"] else 1
        else:
            ap.print_help()
            return 2
    except TwigError as e:
        _out({"ok": False, "reasons": e.reasons})
        return 1
    except FlagsmithError as e:
        _out({"ok": False, "error": str(e)})
        return 1
    except LLMError as e:
        _out({"ok": False, "error": str(e)})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
