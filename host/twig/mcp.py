"""Model Context Protocol server (stdio, JSON-RPC 2.0, stdlib only) that lets
any MCP-capable agent work with a QNX target through QNX-Twig.

Safety model, in layers:
- Read tools are always available.
- Tools that change the target (start, set, abort) exist only with
  --allow-writes. Even then twigd's admission control, schema, latch and
  deadline guardrail decide; the agent cannot bypass them.
- Releasing a latch (clear) and fleet rollout are never exposed: they need a
  person at the CLI.
- Every tool call, allowed or refused, is appended to a hash-chained audit
  log (`twig verify mcp-audit.jsonl`)."""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from typing import Callable

from . import agents, debt, incident, ledger
from .ledger import AuditLog
from .llm import ChatLLM, LLMError
from .memory import Memory
from .target import Spec, Target, TwigError

PROTOCOL = "2025-11-25"


def _brief(r: dict) -> dict:
    return {"id": r["id"], "kind": r["kind"], "state": r["state"],
            "steps": [{"id": s["id"], "state": s["state"], "error": s["error"]} for s in r["steps"]],
            "approvals_pending": [a["id"] for a in r["approvals"] if a["state"] == "pending"]}

S = lambda **p: {"type": "object", "properties": p, "required": [k for k, v in p.items() if not v.pop("optional", False)]}  # noqa: E731
STR = lambda d, optional=False: {"type": "string", "description": d, "optional": optional}  # noqa: E731
SPEC = {"type": "object", "description": "experiment spec: key, control, treatment, id, block_ms, blocks, washout, guard, seed"}



def _verify_file(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return ledger.verify(f)

class Server:
    def __init__(self, target: Target | None, allow_writes: bool = False, audit: AuditLog | None = None,
                 memory: Memory | None = None, llm=None, sources: list[str] | None = None, system=None):
        self.t, self.allow_writes = target, allow_writes
        self.audit = audit or AuditLog("mcp-audit.jsonl")
        self.memory, self.llm, self.sources = memory or Memory(), llm, sources or []
        self.tools: dict[str, tuple[dict, Callable, bool]] = {}
        r = self._reg
        r("twig_flags", "Live flag catalog of the QNX target: keys, types, values, variants, owners.", S(), lambda a: self._tg().flags())
        r("twig_clients", "Real-time apps registered with twigd (period, budget, window).", S(), lambda a: self._tg().clients())
        r("twig_status", "Current experiment state on the target.", S(), lambda a: self._tg().status())
        r("twig_validate", "Ask twigd's admission control whether an experiment spec is safe. Changes nothing.",
          S(spec=dict(SPEC)), lambda a: self._tg().validate(Spec.from_dict(a["spec"])))
        r("twig_ask", "Answer a QNX question from curated QNX 8.0 notes, with citations.",
          S(question=STR("question"), lang=STR("answer language, e.g. Hindi, Tamil", True)), self._ask)
        r("twig_incidents", "Diagnose incidents (rollbacks, baseline breaches, telemetry loss, restarts, tampering) "
          "in a twigd event log.", S(events=STR("path to events.jsonl")), lambda a: incident.diagnose(a["events"]))
        r("twig_verify", "Verify the SHA-256 hash chain of an event or audit log.", S(events=STR("path")),
          lambda a: _verify_file(a["events"]))
        r("twig_memory_recall", "Prior experiment results on this fleet (optionally for one flag).",
          S(key=STR("flag key", True)), lambda a: self.memory.recall(a.get("key")))
        r("twig_decision", "Fleet-level evidence state (PROVEN/BLOCKED/CONFLICTING/UNPROVEN) for flag=value.",
          S(key=STR("flag key"), treatment=STR("value or variant name")), self._decision)
        r("twig_debt", "Flag-debt worklist: pending rollouts, dead variants, flags to hard-code.",
          S(), lambda a: debt.audit(self._tg().flags() if self.t else None, self.sources, self.memory))
        r("twig_start", "Start a guarded switchback experiment on the target (twigd may refuse).",
          S(spec=dict(SPEC)), lambda a: self._tg().start(Spec.from_dict(a["spec"])), write=True)
        r("twig_set", "Set a flag value (twigd refuses values outside the schema or latched by the guardrail).",
          S(key=STR("flag key"), value=STR("value or variant name")), lambda a: self._tg().set(a["key"], a["value"]), write=True)
        r("twig_abort", "Abort the running experiment; control values are restored.", S(), lambda a: self._tg().abort(), write=True)

        self.sys = system
        if system is not None:
            self._with_system(system)

    def _with_system(self, sys_) -> None:
        """Expose the registry's MCP-allowed skills through the gateway, plus intents
        that become approval-gated workflow runs."""
        from .workflow import Ctx
        self.grant = sys_.identity.grant("mcp", None, ttl=24 * 3600)
        user = sys_.store.one("SELECT id FROM principals WHERE id='user:mcp-client'")
        if not user:
            sys_.identity.add_user("mcp-client", ["operator"])
        self.mcp_user = sys_.identity.s.one("SELECT * FROM principals WHERE id='user:mcp-client'")
        self.mcp_user.update(roles=["operator"], scopes=["org"], perms=["read", "intent", "comment", "cancel"])
        for name in sys_.identity.policy["agents"]["mcp"]:
            sk = sys_.registry.get(name)
            if not sk:
                continue

            def fn(a, _n=name):
                c = sys_.gateway.invoke(self.grant, _n, a, Ctx(sys_, None, None, "org", ["org"]))
                if not c.ok:
                    raise ValueError(c.error)
                return {"untrusted": True, "data": c.result, "injection_flags": c.flags} if c.untrusted else c.result
            self.tools["skill_" + name.replace(".", "_")] = ({
                "name": "skill_" + name.replace(".", "_"), "description": f"[skill {sk.name} v{sk.version}] {sk.purpose}",
                "inputSchema": sk.input, "annotations": {"readOnlyHint": True}}, fn, False)
        intent_schema = {"type": "object", "properties": {"text": {"type": "string"}, "lang": {"type": "string"}},
                         "required": ["text"]}
        self.tools["twig_intent"] = ({"name": "twig_intent", "description": "Start a workflow from a natural-language "
                                      "intent (experiment, investigate, rollout, status, debt, question). Steps that act "
                                      "on targets wait for a human approval in the Twig console.",
                                      "inputSchema": intent_schema, "annotations": {"readOnlyHint": False}},
                                     lambda a: _brief(sys_.engine.create(a["text"], self.mcp_user, a.get("lang"), "mcp")),
                                     False)
        self.tools["twig_run"] = ({"name": "twig_run", "description": "State, steps, approvals and view of a run.",
                                   "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                                                   "required": ["id"]}, "annotations": {"readOnlyHint": True}},
                                  lambda a: {**_brief(sys_.engine.run(a["id"])), "view": sys_.ui.compose(a["id"])}, False)

    def _reg(self, name, desc, schema, fn, write=False):
        for p in schema["properties"].values():
            p.pop("optional", None)
        if write and not self.allow_writes:
            return
        self.tools[name] = ({"name": name, "description": desc, "inputSchema": schema,
                             "annotations": {"readOnlyHint": not write, "destructiveHint": False}}, fn, write)

    def _tg(self) -> Target:
        if self.t is None:
            raise TwigError("no target configured (use --target or --local)")
        return self.t

    def _ask(self, a):
        try:
            return asdict(agents.ask(a["question"], self.llm or ChatLLM(), lang=a.get("lang")))
        except LLMError as e:
            return {"error": str(e)}

    def _decision(self, a):
        v = a["treatment"]
        if self.t:
            f = next((x for x in self.t.flags().get("flags", []) if x["key"] == a["key"]), None)
            from .target import resolve_value
            v = resolve_value(f, v) if f else v
        return self.memory.decision(a["key"], v)

    # ------------------------------------------------------------ JSON-RPC --
    def handle(self, msg: dict) -> dict | None:
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            return None  # notification
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "qnx-twig", "version": "0.3"},
                   "instructions": "QNX-Twig: tools to inspect and experiment on a QNX 8.0 real-time target. "
                                   "The target's twigd has the final say on every change."}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": [t[0] for t in self.tools.values()]}
        elif method == "tools/call":
            res = self.call(params.get("name"), params.get("arguments") or {})
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}

    def call(self, name: str, args: dict) -> dict:
        if name not in self.tools:
            hint = " (start the server with --allow-writes)" if name in ("twig_start", "twig_set", "twig_abort") else \
                   " (needs a person at the CLI)" if name in ("twig_clear", "twig_rollout") else ""
            self.audit.append("mcp_refused", tool=name, args=args, reason="not exposed" + hint)
            return {"isError": True, "content": [{"type": "text", "text": f"tool {name} is not available{hint}"}]}
        _, fn, write = self.tools[name]
        try:
            out, err = fn(args), False
        except TwigError as e:
            out, err = {"ok": False, "reasons": e.reasons}, True
        except (KeyError, TypeError, ValueError, OSError) as e:
            out, err = {"ok": False, "error": f"{type(e).__name__}: {e}"}, True
        self.audit.append("mcp_call", tool=name, args=args, write=write, ok=not err)
        res = {"isError": err, "content": [{"type": "text", "text": json.dumps(out, default=str, ensure_ascii=False)}]}
        if isinstance(out, dict) and not err:
            res["structuredContent"] = json.loads(json.dumps(out, default=str))
        return res

    def serve(self, rin=sys.stdin, rout=sys.stdout) -> None:
        for line in rin:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                rout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                       "error": {"code": -32700, "message": "parse error"}}) + "\n")
                rout.flush()
                continue
            r = self.handle(msg)
            if r is not None:
                rout.write(json.dumps(r, default=str) + "\n")
                rout.flush()
