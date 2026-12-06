"""twig — host CLI for QNX-Twig.

  python3 -m twig [--target user@qnx | --local] COMMAND ...

TwigBench (scenarios A-I on a QNX target or the Linux simulation build):
  bench doctor | build | list | run [ID|all] [--target H] | report DIR | compare A B
Target control (via on-target twigctl):
  flags | clients | status | abort [ID] | clear KEY | set KEY VALUE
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
  gate DIR [--policy F] [--require-platform P] [--sarif|--junit|--json OUT]   CI verdict (docs/CI_GATE.md)
  incident EVENTS [--narrate] [--lang L]       AI SRE: incidents, root cause, actions
  why TRACE.txt [--events EVENTS] [--names PIDS] [--markdown]
                                               QNX kernel trace (traceprinter text): why a deadline missed
Fleet memory and operations:
  memory remember EVENTS --device D | recall [KEY] | decision KEY VALUE
         | improve | forget [--id F] [--key K] [--device D] | graph
  debt [--src DIR ...]                         flag-debt worklist (rollouts, dead variants)
  rollout KEY VALUE --fleet FILE [--stages 1,25,100] [--soak S] [--yes] [--force]
  mcp [--allow-writes] [--src DIR ...]         MCP server on stdio for AI agents
TWIG Exchange (portable, evidence-carrying experiment capsules):
  exchange create EVENTS --exp ID [--publisher P]  package an experiment (preview: exchange preview ...)
  exchange import FILE|GIST_URL | verify FILE      bring someone's capsule in (checked, never executed)
  exchange list | inspect ID | explain ID | search WORDS | compare A B | compat ID --device D
  exchange reproduce ID --as NAME [--device D]     a guarded local run (approval + twigd admission)
  exchange publish ID --visibility unlisted|public --yes   (needs TWIG_GITHUB_TOKEN; unlisted is not private)
  exchange create ... --location here|"CITY@LAT,LON"   opt-in, city precision, shown as declared
  geo sites | geo here | geo set SITE_ID|"CITY@LAT,LON" --as APPROVER | geo clear --as APPROVER
Unified system (one store: $TWIG_HOME/twig.db; fleet: $TWIG_FLEET or --target):
  serve [--port 8765] [--sim N]                web console + API + worker (--sim: N simulated targets)
  user add NAME --role viewer|operator|approver|admin
  do "INTENT" [--as NAME] [--lang L] [--wait]  start a workflow from an intent
  runs | run ID | approve APPROVAL [--reject] [--reason R] --as NAME | cancel RUN --as NAME
  resume                                       reconcile and requeue steps after a crash
  kg query ENTITY | kg history ENTITY REL | kg forget --entity E | kg merge KEEP DROP | kg gc
  caps [set NAME on|off [--scope S] [--percent P]]   capabilities (feature management)
  kill on|off                                  stop every agent tool call immediately
  journal verify | journal export FILE         the hash-chained system journal
  trace RUN [--otlp FILE]                      OpenTelemetry spans of a run (OTLP/JSON)
  eval [intent|planner|workflow|all] [--ablate STEP] | eval capture RUN
  skills                                       skill registry (schemas, permissions, evals)
  backup FILE                                  consistent copy of the store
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
        t, device = Target(local_runner(), a.bindir), "local"
    else:
        device = a.target or os.environ.get("TWIG_TARGET")
        if not device:
            sys.exit("twig: set --target user@host (or TWIG_TARGET), or use --local on the QNX target")
        t = Target(ssh_runner(device), a.bindir)
    _anchor_into_store(t, device)
    return t


def _anchor_into_store(t: Target, device: str) -> None:
    """Every ledger head this CLI sees is anchored in the host store
    ($TWIG_DB, default ~/.twig/twig.db) under the device name, so
    `twig verify events.jsonl --device <same name>` can check it later.
    TWIG_NO_ANCHOR=1 turns this off (e.g. on a read-only host)."""
    if os.environ.get("TWIG_NO_ANCHOR"):
        return
    state: dict = {}

    def on_ledger(led):
        try:
            if "s" not in state:
                from .journal import Journal
                from .store import Store
                st = Store()
                st.migrate()
                state["s"], state["j"] = st, Journal(st)
            from .system import record_anchor
            record_anchor(state["s"], state["j"], device, led)
        except Exception as e:  # noqa: BLE001 - anchoring must not break the command; say so
            print(f"twig: warning: could not anchor the target ledger head: {type(e).__name__}: {e}", file=sys.stderr)
    t.on_ledger = on_ledger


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


def _system(a, sim: int = 0):
    from .system import System
    devices = None
    if sim:
        from .sim import SimTwigd
        devices = {f"sim-{i}": Target(SimTwigd(seed=i + 1)) for i in range(sim)}
    elif a.target or a.local:
        devices = {"default": _target(a)}
    return System(devices=devices, sources=[os.path.join(os.path.dirname(__file__), "..", "..", "target")])


def _who(S, name: str | None):
    name = name or os.environ.get("TWIG_USER")
    r = S.store.one("SELECT * FROM principals WHERE id=?", (f"user:{name}",)) if name else None
    if not r:
        sys.exit("twig: pass --as NAME (a user created with 'twig user add')")
    r["roles"], r["scopes"] = json.loads(r["roles"]), json.loads(r["scopes"])
    r["perms"] = sorted({p for role in r["roles"] for p in S.identity.policy["humans"].get(role, [])})
    return r


def _system_cmd(a, c: str, rest: list[str]) -> int:
    p = argparse.ArgumentParser(prog=f"twig {c}")
    p.add_argument("args", nargs="*")
    p.add_argument("--as", dest="who")
    p.add_argument("--role", action="append", default=[])
    p.add_argument("--lang")
    p.add_argument("--wait", action="store_true")
    p.add_argument("--reject", action="store_true")
    p.add_argument("--reason", default="")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--sim", type=int, default=0)
    p.add_argument("--scope", default="org")
    p.add_argument("--percent", type=int, default=100)
    p.add_argument("--entity")
    p.add_argument("--otlp")
    p.add_argument("--ablate")
    o = p.parse_args(rest)
    S = _system(a, o.sim)
    E, args = S.engine, o.args
    if c == "serve":
        from .server import serve
        httpd = serve(S, o.host, o.port)
        if o.sim:
            print(f"SIMULATED fleet of {o.sim} targets (no QNX hardware; nothing measured)", file=sys.stderr)
        print(f"twig console on http://{o.host}:{o.port}  (store {S.store.path})", file=sys.stderr)
        import signal

        def _term(*_):          # SIGTERM (docker stop, a supervisor) shuts down as cleanly as Ctrl-C
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, _term)
        try:
            while True:
                import time
                time.sleep(3600)
        except KeyboardInterrupt:
            httpd.shutdown()
            httpd.server_close()
            S.engine.stop()
            S.store.close()
        return 0
    if c == "user":
        if len(args) != 2 or args[0] != "add" or not o.role:
            sys.exit("twig user add NAME --role viewer|operator|approver|admin")
        _out({"user": args[1], "roles": o.role, "token": S.identity.add_user(args[1], o.role),
              "note": "the token is shown once; store it like a password"})
        return 0
    if c == "do":
        r = E.create(" ".join(args), _who(S, o.who), o.lang, "cli", scope=o.scope)
        r = E.drive(r["id"], timeout=600 if o.wait else 5)
        _out({"run": r["id"], "state": r["state"], "view": S.ui.compose(r["id"])})
        return 0 if r["state"] != "failed" else 1
    if c == "runs":
        _out(S.store.q("SELECT id, kind, state, intent, created_by FROM runs ORDER BY created DESC LIMIT 50"))
        return 0
    if c == "run":
        _out({"run": E.run(args[0]), "view": S.ui.compose(args[0])})
        return 0
    if c == "approve":
        r = E.approve(args[0], _who(S, o.who), not o.reject, o.reason)
        r = E.drive(r["id"], timeout=600 if o.wait else 5)
        _out({"run": r["id"], "state": r["state"]})
        return 0
    if c == "cancel":
        _out({"state": E.cancel(args[0], _who(S, o.who))["state"]})
        return 0
    if c == "resume":
        _out({"resumed": E.resume_all()})
        return 0
    if c == "kg":
        op = args[0] if args else "query"
        if op == "query":
            e = S.kg.resolve(args[1]) if len(args) > 1 else None
            _out(S.kg.graph(e["id"] if e else None))
        elif op == "history":
            e = S.kg.resolve(args[1])
            _out(S.kg.history(e["id"] if e else args[1], args[2]))
        elif op == "forget":
            e = S.kg.resolve(o.entity) if o.entity else None
            _out({"forgotten": S.kg.forget(entity=e["id"] if e else o.entity, actor="cli")})
        elif op == "merge":
            _out({"edges_moved": S.kg.merge(args[1], args[2], "cli")})
        elif op == "gc":
            _out({"expired": S.kg.gc()})
        return 0
    if c == "caps":
        if args[:1] == ["set"]:
            _out(S.caps.set(args[1], o.scope, args[2] == "on", o.percent, "cli"))
        else:
            _out(S.caps.all(None))
        return 0
    if c == "kill":
        S.store.meta("kill_switch", "1" if args[:1] == ["on"] else "0")
        S.journal.append("kill_switch", actor="cli", on=args[:1] == ["on"])
        _out({"kill_switch": args[:1] == ["on"]})
        return 0
    if c == "journal":
        _out(S.journal.export(args[1]) if args[:1] == ["export"] else S.journal.verify())
        return 0
    if c == "trace":
        r = E.run(args[0])
        _out(S.telemetry.export(r["trace_id"], o.otlp) if o.otlp or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
             else S.telemetry.spans(r["trace_id"]))
        return 0
    if c == "eval":
        from . import evals
        if args[:1] == ["capture"]:
            _out(evals.capture(S, args[1]))
            return 0
        if o.ablate:
            _out(evals.ablate(o.ablate))
            return 0
        which = args[0] if args else "all"
        out = []
        for name, fn in (("intent", evals.intent_suite), ("planner", evals.planner_suite), ("workflow", evals.workflow_suite)):
            if which in (name, "all"):
                r = fn()
                evals.record(S.store, r)
                out.append({"suite": r["suite"], "score": r["score"], "passed": r["passed"], "n": r["n"],
                            "failed": [x["id"] for x in r["rows"] if not x["ok"]],
                            "regressions": evals.regressions(S.store, r["suite"])})
        _out(out)
        return 0 if all(x["score"] == 1.0 for x in out) else 1
    if c == "skills":
        _out(S.registry.cards())
        return 0
    if c == "backup":
        _out({"backup": S.store.backup(args[0])})
        return 0
    return 2


def _parse_place(text: str) -> dict:
    """ "CITY@LAT,LON" -> {label, lat, lon} (validated by geo.place)."""
    from .geo import GeoError, place
    label, at, coords = text.rpartition("@")
    lat, comma, lon = coords.partition(",")
    if not at or not comma:
        raise GeoError('write a place as "CITY@LAT,LON", e.g. "Berlin@52.5,13.4"')
    return place({"label": label, "lat": lat, "lon": lon})


def _geo_cmd(a, rest: list[str]) -> int:
    """twig geo: the sourced QNX sites and where this installation is."""
    from . import geo
    p = argparse.ArgumentParser(prog="twig geo")
    p.add_argument("op", nargs="?", default="here", choices=["sites", "here", "set", "clear"])
    p.add_argument("args", nargs="*")
    p.add_argument("--as", dest="who")
    o = p.parse_args(rest)
    if o.op == "sites":
        st = geo.sites()
        _out({"as_of": st["as_of"], "about": st["about"],
              "sites": [{k: s[k] for k in ("id", "name", "city", "country", "kind", "source")} for s in st["sites"]]})
        return 0
    S = _system(a)
    if o.op == "here":
        _out({"here": S.geo.here()})
        return 0
    if not o.who:
        sys.exit(f"twig geo {o.op} needs --as NAME (an approver)")
    user = _who(S, o.who)
    if not S.identity.can(user, "approve"):
        sys.exit("only an approver can say where this installation is")
    try:
        if o.op == "clear":
            S.geo.clear_here(user["id"])
            _out({"here": None})
        else:
            if not o.args:
                sys.exit('twig geo set SITE_ID | "CITY@LAT,LON" --as NAME   (site ids: twig geo sites)')
            arg = o.args[0]
            _out({"here": S.geo.set_here({"site": arg} if "@" not in arg else _parse_place(arg), user["id"])})
    except geo.GeoError as e:
        _out({"ok": False, "error": str(e)})
        return 1
    return 0


def _exchange_cmd(a, rest: list[str]) -> int:
    """twig exchange: create, share, import, compare and reproduce experiment capsules."""
    from . import capsule as C
    from .exchange import ExchangeError
    from .share import FileProvider, ShareError, providers
    p = argparse.ArgumentParser(prog="twig exchange", description="TWIG Exchange: portable, evidence-carrying "
                                "experiment capsules. Knowledge travels; safety authority stays local.")
    p.add_argument("op", nargs="?", default="list", choices=[
        "list", "experiments", "preview", "create", "inspect", "export", "import", "verify", "compare", "compat",
        "plan", "reproduce", "publish", "search", "explain", "providers"])
    p.add_argument("args", nargs="*")
    p.add_argument("--exp", help="experiment id inside the events file")
    p.add_argument("--dataset", help="a stored dataset id instead of an events file")
    p.add_argument("--title")
    p.add_argument("--publisher", default="anonymous", help="the pseudonym recipients will see")
    p.add_argument("--description", default="")
    p.add_argument("--environment", help="declared: qemu | board | vm | linux-sim (where you ran it)")
    p.add_argument("--location", help='opt-in: "here" (this installation\'s site) or "CITY@LAT,LON"; '
                   "rounded to 0.1 degree and shown to recipients as declared, never verified")
    p.add_argument("--qnx-version")
    p.add_argument("--arch")
    p.add_argument("--include-raw", action="store_true", help="also disclose per-window telemetry (off by default)")
    p.add_argument("--no-evidence", action="store_true", help="report only: disclose no ledger lines")
    p.add_argument("--out", help="export path (default <id>.twig-capsule.json)")
    p.add_argument("--device", default="default")
    p.add_argument("--visibility", choices=["unlisted", "public"], help="required for publish; unlisted is NOT private")
    p.add_argument("--yes", action="store_true", help="confirm an outward action (publish)")
    p.add_argument("--as", dest="who")
    p.add_argument("--flag")
    p.add_argument("--source")
    o = p.parse_args(rest)
    if o.op == "providers":
        _out(providers())
        return 0
    if o.op == "verify":
        try:
            if not o.args:
                sys.exit("twig exchange verify FILE")
            c = C.parse(FileProvider().read(o.args[0]))
            r = C.validate(c)
        except (C.CapsuleError, ShareError) as e:
            _out({"ok": False, "reasons": getattr(e, "reasons", [str(e)])})
            return 1
        _out({"ok": True, "capsule_id": c["capsule_id"], "source": r["source"], "meaning": C.SOURCE_TEXT[r["source"]],
              "integrity": r["integrity"], "chain": r["chain"], "rederived": r["rederived"], "warnings": r["warnings"],
              "note": "checked, not imported; integrity and chain consistency are not proof the publisher is honest"})
        return 0
    S = _system(a)
    X = S.exchange
    user = _who(S, o.who) if o.who else None
    decl = {k: v for k, v in (("qnx_version", o.qnx_version), ("architecture", o.arch)) if v}
    opts = dict(title=o.title, publisher=o.publisher, description=o.description, environment=o.environment,
                include_raw=o.include_raw, include_evidence=not o.no_evidence, declared=decl)
    try:
        if o.location and o.op in ("preview", "create"):
            from .geo import GeoError
            try:
                opts["location"] = S.geo.here() if o.location == "here" else _parse_place(o.location)
            except GeoError as e:
                raise ExchangeError(f"--location: {e}") from None
            if not opts["location"]:
                raise ExchangeError("--location here: this installation has no site yet (twig geo set ...)")
        if o.op == "list":
            s = X.sections(user)
            _out({"counts": s["counts"], "mine": s["mine"], "received": s["received"]})
        elif o.op == "experiments":
            _out(X.experiments())
        elif o.op in ("preview", "create"):
            path = o.args[0] if o.args else None
            if not o.exp or not (path or o.dataset):
                sys.exit(f"twig exchange {o.op} EVENTS.jsonl --exp ID  (or --dataset D --exp ID)")
            if o.op == "preview":
                _out(X.preview(dataset=o.dataset, path=path, exp=o.exp, **opts)["preview"])
            else:
                r = X.create(user=user, dataset=o.dataset, path=path, exp=o.exp, **opts)
                out = o.out or FileProvider.default_name(r["capsule_id"])
                FileProvider().export(X.export(r["capsule_id"], user), out)
                _out({**r, "exported": out, "published": False,
                      "next": "send the file by any channel, or: twig exchange publish ID --visibility unlisted --yes"})
        elif o.op == "inspect":
            d = X.detail(X.resolve(o.args[0] if o.args else "latest", user)["id"], user)
            X.mark_inspected(d["card"]["id"], user)
            _out({"card": d["card"], "trust": d["trust"], "assessment": d["assessment"], "history": d["history"]})
        elif o.op == "export":
            r = X.resolve(o.args[0] if o.args else "latest", user)
            out = o.out or FileProvider.default_name(r["id"])
            _out(FileProvider().export(X.export(r["id"], user), out))
        elif o.op == "import":
            if not o.args:
                sys.exit("twig exchange import FILE.json | https://gist.github.com/USER/ID")
            src = o.args[0]
            if src.startswith("https://") or __import__("re").fullmatch(r"[0-9a-f]{20,40}", src):
                _out(X.import_url(src, user=user))
            else:
                _out(X.import_text(FileProvider().read(src), user=user, source={"kind": "file",
                                                                                 "name": os.path.basename(src)}))
        elif o.op == "compare":
            if len(o.args) != 2:
                sys.exit("twig exchange compare A B")
            _out(X.compare(o.args[0], o.args[1], user))
        elif o.op in ("compat", "plan"):
            r = X.compatibility(o.args[0] if o.args else "latest", o.device, user)
            _out(r if o.op == "compat" else {"reproducible": r["reproducible"], "missing": r["missing"],
                                             "plan": r["plan"], "profile_errors": r["profile_errors"]})
        elif o.op == "reproduce":
            if not user:
                sys.exit("twig exchange reproduce ID --as NAME (the run's start step then needs an approver)")
            _out(X.reproduce(o.args[0] if o.args else "latest", user, o.device))
        elif o.op == "publish":
            if not o.args or not o.visibility:
                sys.exit("twig exchange publish ID --visibility unlisted|public --yes   (unlisted is NOT private)")
            if not o.yes:
                _out({"published": False, "would_publish": X.resolve(o.args[0], user)["id"], "visibility": o.visibility,
                      "warning": "anyone with the link can read an unlisted gist" if o.visibility == "unlisted" else
                      "public gists are listed and searchable", "confirm": "re-run with --yes"})
                return 1
            _out(X.publish(X.resolve(o.args[0], user)["id"], o.visibility, user=user, confirmed=True))
        elif o.op == "search":
            f = {k: v for k, v in (("flag", o.flag), ("source", o.source)) if v}
            _out(X.search(user, " ".join(o.args), **f))
        elif o.op == "explain":
            print(X.explain(o.args[0] if o.args else "latest", user))
    except (ExchangeError, C.CapsuleError) as e:
        _out({"ok": False, "reasons": e.reasons})
        return 1
    except ShareError as e:
        _out({"ok": False, "kind": e.kind, "error": str(e)})
        return 1
    except KeyError as e:
        _out({"ok": False, "error": f"not found: {e.args[0] if e.args else e}"})
        return 1
    return 0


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
        if c == "exchange":
            return _exchange_cmd(a, rest)
        if c == "geo":
            return _geo_cmd(a, rest)
        from . import studio
        if c in studio.COMMANDS:
            return studio.main(c, rest)
        if c == "bench":
            from . import bench
            return bench.main(rest)
        if c == "gate":
            from . import gate
            return gate.main(rest)
        if c == "why":
            from . import kev
            return kev.main(rest)
        if c in ("flags", "clients", "status"):
            _out(getattr(_target(a), c)())
        elif c == "abort":
            _out(_target(a).abort(rest[0] if rest else None))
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
            from .memory import Memory
            planner = agents.RulePlanner() if o.rules else agents.LLMPlanner(ChatLLM(), memory=Memory())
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
                lang = os.environ.get("TWIG_LANG")
                ans = agents.ask(q, ChatLLM(), lang=lang)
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
                        notes.append((r["id"], agents.explain(r, llm, lang=os.environ.get("TWIG_LANG"))))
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
            p.add_argument("--device", help="also check every head the host anchored for this device "
                                            "(twig status/commands record them in the host journal)")
            p.add_argument("--db", help="host store holding the anchors (default: $TWIG_DB)")
            o = p.parse_args(rest)
            with open(o.events, encoding="utf-8") as f:
                lines = f.readlines()
            r = ledger.verify(lines, o.head)
            if o.device:
                from .store import Store
                st = Store(o.db or os.environ.get("TWIG_DB") or None)
                anc = st.q("SELECT seq, head, t FROM anchors WHERE device=? ORDER BY id", (o.device,))
                missing = [a for a in anc if not ledger.contains(lines, a["head"])]
                r["anchors_checked"], r["anchors_missing"] = len(anc), missing
                if missing:
                    r["ok"] = False
                    r["error"] = (f"{len(missing)} anchored head(s) not in this file: it was truncated or "
                                  "rewritten after the host observed it (or it is a different/rotated file)")
            _out(r)
            return 0 if r["ok"] else 1
        elif c == "incident":
            from . import incident
            p = argparse.ArgumentParser(prog="twig incident")
            p.add_argument("events")
            p.add_argument("--narrate", action="store_true", help="add an LLM narration (cites evidence lines)")
            p.add_argument("--lang", default=os.environ.get("TWIG_LANG"), help="narration language, e.g. Hindi")
            o = p.parse_args(rest)
            r = incident.diagnose(o.events)
            if o.narrate:
                try:
                    r["narration"] = incident.narrate(r, ChatLLM(), o.lang)
                except LLMError as e:
                    r["narration"] = {"error": str(e)}
            _out(r)
            return 1 if r["summary"]["critical"] else 0
        elif c == "memory":
            from .memory import Memory
            m = Memory()
            p = argparse.ArgumentParser(prog="twig memory")
            p.add_argument("op", choices=["remember", "recall", "decision", "improve", "forget", "graph"])
            p.add_argument("args", nargs="*")
            p.add_argument("--device")
            p.add_argument("--key")
            p.add_argument("--id")
            o = p.parse_args(rest)
            if o.op == "remember":
                if len(o.args) != 1 or not o.device:
                    sys.exit("twig memory remember EVENTS --device NAME")
                out = {"remembered": m.remember(o.args[0], o.device)}
                out.update(m.improve())
            elif o.op == "recall":
                out = m.recall(o.args[0] if o.args else o.key, o.device)
            elif o.op == "decision":
                if len(o.args) != 2:
                    sys.exit("twig memory decision KEY VALUE")
                v = o.args[1]
                out = m.decision(o.args[0], int(v) if v.lstrip("-").isdigit() else v)
            elif o.op == "improve":
                out = m.improve()
            elif o.op == "forget":
                out = {"forgotten": m.forget(o.id, o.key, o.device)}
            else:
                out = m.graph()
            if o.op in ("remember", "improve", "forget"):
                m.save()
            _out(out)
        elif c == "debt":
            from . import debt
            from .memory import Memory
            p = argparse.ArgumentParser(prog="twig debt")
            p.add_argument("--src", action="append", default=[], help="C source directory (repeatable)")
            p.add_argument("--offline", action="store_true", help="do not contact the target")
            o = p.parse_args(rest)
            cat = None if o.offline else _target(a).flags()
            _out(debt.audit(cat, o.src, Memory()))
        elif c == "rollout":
            from . import rollout as ro
            from .ledger import AuditLog
            from .memory import Memory
            p = argparse.ArgumentParser(prog="twig rollout")
            p.add_argument("key")
            p.add_argument("value")
            p.add_argument("--control", help="value to revert to (default: current value on the first device)")
            p.add_argument("--fleet", required=True, help='JSON {"devices":[{"name","target"}]} or "name user@host" lines')
            p.add_argument("--stages", default="1,25,100")
            p.add_argument("--soak", type=float, default=30.0, help="seconds to watch each stage")
            p.add_argument("--audit", default="rollout-audit.jsonl")
            p.add_argument("--yes", action="store_true", help="approve every stage without asking")
            p.add_argument("--force", action="store_true", help="roll out without PROVEN evidence (audited)")
            o = p.parse_args(rest)
            devs = ro.load_fleet(o.fleet, lambda h: Target(local_runner() if h == "local" else ssh_runner(h), a.bindir))

            def approve(stage):
                if o.yes:
                    return True
                print(json.dumps(stage, indent=1, default=str), file=sys.stderr)
                return input(f"approve stage {stage['percent']}% ({len(stage['devices'])} devices)? [y/N] ").strip().lower() == "y"
            _out(ro.rollout(devs, o.key, o.value, o.control, [int(x) for x in o.stages.split(",")], o.soak,
                            Memory(), AuditLog(o.audit), approve, o.force))
        elif c in ("serve", "user", "do", "runs", "run", "approve", "cancel", "resume", "kg", "caps", "kill", "journal",
                   "trace", "eval", "skills", "backup"):
            return _system_cmd(a, c, rest)
        elif c == "mcp":
            from .ledger import AuditLog
            from .mcp import Server
            p = argparse.ArgumentParser(prog="twig mcp")
            p.add_argument("--allow-writes", action="store_true")
            p.add_argument("--src", action="append", default=[])
            p.add_argument("--audit", default="mcp-audit.jsonl")
            o = p.parse_args(rest)
            t = _target(a) if (a.local or a.target or os.environ.get("TWIG_TARGET")) else None
            sys_ = None
            if os.environ.get("TWIG_FLEET") or os.environ.get("TWIG_TARGET") or a.target or a.local:
                from .system import System
                sys_ = System(devices={"default": t} if t else None, sources=o.src)
            Server(t, o.allow_writes, AuditLog(o.audit), sources=o.src, system=sys_).serve()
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
