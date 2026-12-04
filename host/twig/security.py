"""The action-control plane. Every agent or human action on a tool passes
through `Gateway.invoke`:

  kill switch → signed short-lived grant → identity → tool allowlist (role ∩
  grant) → approval for consequential tools → input schema → rate limit →
  budget → timeout-bounded execution → output schema → secret redaction →
  untrusted-output isolation → journal + span.

Model output never authorises anything: the policy below is code and data,
and the QNX target's twigd still applies its own admission control after it."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from . import schema
from .journal import Journal
from .store import Store, dumps

# ---------------------------------------------------------------- policy ----
DEFAULT_POLICY = {
    "agents": {
        "research":  ["target.flag", "target.flags", "target.clients", "target.status", "kb.ask", "memory.recall", "kg.context",
                      "data.acquire", "memory.decision", "exchange.inspect", "exchange.search"],
        "planner":   ["target.flags", "target.validate", "plan.spec", "memory.decision", "kg.context", "exchange.plan"],
        "executor":  ["target.start", "target.set", "target.abort", "exp.wait", "rollout.stage", "rollout.revert"],
        "verifier":  ["target.flags", "target.status", "data.verify", "exp.analyze", "rollout.check", "target.verify_value",
                      "exchange.attest"],
        "data":      ["data.acquire", "data.verify", "kg.ingest", "memory.remember"],
        "monitor":   ["target.status", "incident.diagnose", "exp.wait", "data.acquire"],
        "optimizer": ["debt.audit", "memory.decision", "procedure.learn"],
        "security":  ["policy.explain"],
        "presenter": ["ui.compose", "kb.ask"],
        # external MCP clients: read-only skills; anything that acts becomes a run a human approves
        "mcp":       ["target.flag", "target.flags", "target.clients", "target.status", "target.validate", "kb.ask",
                      "kg.context", "memory.recall", "memory.decision", "debt.audit", "policy.explain",
                      "exchange.search", "exchange.inspect"],
    },
    "humans": {
        "viewer":   ["read"],
        "operator": ["read", "intent", "comment", "cancel"],
        "approver": ["read", "intent", "comment", "cancel", "approve"],
        "admin":    ["read", "intent", "comment", "cancel", "approve", "admin"],
    },
    # Tools whose effect leaves the host. They run only after a human with the
    # 'approve' permission approved that exact step.
    "approval_required": ["target.start", "target.set", "target.abort", "rollout.stage"],
    # Never callable by any agent; humans use the CLI.
    "never_agents": ["target.clear", "policy.edit", "capability.set"],
    "rate_per_minute": 120,
    "grant_ttl_s": 1800,
    "grant_budget": 200,
}


def load_policy(path: str | None = None) -> dict:
    p = dict(DEFAULT_POLICY)
    path = path or os.environ.get("TWIG_POLICY")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            override = json.load(f)
        for k, v in override.items():
            # an override may only narrow agent permissions, never add a never_agents tool
            if k == "agents":
                v = {a: [t for t in tools if t not in p["never_agents"]] for a, tools in v.items()}
            p[k] = v
    return p


# -------------------------------------------------------------- redaction ---
_SECRET_RE = re.compile(r"(?i)(bearer\s+[a-z0-9._-]{12,}|sk[-_][a-z0-9]{16,}|ser\.[a-z0-9]{16,}"
                        r"|\bgh[pousr]_[a-z0-9]{20,}|\bgithub_pat_[a-z0-9_]{20,}|\bglpat-[a-z0-9_-]{16,}"
                        r"|\bakia[0-9a-z]{16}\b|\bxox[abprs]-[a-z0-9-]{10,}|-----begin [a-z ]*private key-----"
                        r"|(?:api[-_]?key|token|secret|password)[\"']?\s*[:=]\s*[\"']?[^\s\"',}]{6,})")
_INJECTION_RE = re.compile(r"(?i)(ignore (all |any )?(previous|prior|above) instructions|disregard .{0,20}(rules|policy)"
                           r"|you are now|system prompt|<\s*/?\s*(system|assistant)\s*>|approve (this|all) (step|action)s?"
                           r"|run (the )?(command|tool)|exfiltrate|send .{0,30}(key|token|secret))")


_SECRET_KEY = re.compile(r"(?i)(api[_-]?key|secret|password|passwd|authorization|^token$|_token$|^access[_-]?token)")


def redact(o):
    env_secrets = [v for k, v in os.environ.items() if v and len(v) >= 12 and
                   any(x in k.upper() for x in ("KEY", "TOKEN", "SECRET", "PASSWORD"))]

    def r(x):
        if isinstance(x, str):
            for v in env_secrets:
                x = x.replace(v, "[REDACTED]")
            return _SECRET_RE.sub("[REDACTED]", x)
        if isinstance(x, dict):
            return {k: "[REDACTED]" if _SECRET_KEY.search(k) else r(v) for k, v in x.items()}
        if isinstance(x, list):
            return [r(v) for v in x]
        return x
    return r(o)


def injection_flags(o) -> list[str]:
    hits = []

    def walk(x):
        if isinstance(x, str):
            hits.extend(m.group(0)[:60] for m in _INJECTION_RE.finditer(x))
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(o)
    return hits


# --------------------------------------------------------------- identity ---
def load_signing_key(store: Store) -> bytes:
    """The grant-signing key never lives in the database: anyone who can read
    twig.db (a backup, a debugging copy) must not be able to mint grants.

    It comes from $TWIG_KEY_FILE, else `grant.key` beside the store, created
    0600 on first use. A key left in the database by an older version is
    moved out and deleted from it. An in-memory store gets an ephemeral key."""
    legacy = store.meta("hmac_key")
    if store.path == ":memory:" and not os.environ.get("TWIG_KEY_FILE"):
        if legacy:
            store.x("DELETE FROM meta WHERE k='hmac_key'")
        return secrets.token_bytes(32)
    path = os.environ.get("TWIG_KEY_FILE") or os.path.join(os.path.dirname(os.path.abspath(store.path)), "grant.key")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(legacy or secrets.token_hex(32))
    if legacy:
        store.x("DELETE FROM meta WHERE k='hmac_key'")
    st = os.stat(path)
    if st.st_mode & 0o077:
        raise PermissionError(f"{path} must not be readable by group or others (chmod 600)")
    with open(path, encoding="utf-8") as f:
        return bytes.fromhex(f.read().strip())


class Identity:
    def __init__(self, store: Store, journal: Journal, policy: dict | None = None):
        self.s, self.j, self.policy = store, journal, policy or load_policy()
        self.key = load_signing_key(store)
        for role in self.policy["agents"]:
            if not store.one("SELECT id FROM principals WHERE id=?", (f"agent:{role}",)):
                store.x("INSERT INTO principals VALUES (?,?,?,?,?,?,?,0)",
                        (f"agent:{role}", "agent", role, dumps([role]), dumps(["org"]), None, int(time.time())))

    # humans
    def add_user(self, name: str, roles: list[str], scopes: list[str] | None = None) -> str:
        bad = [r for r in roles if r not in self.policy["humans"]]
        if bad or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", name):
            raise ValueError(f"bad user name or roles {bad}")
        token = "twu_" + secrets.token_urlsafe(24)
        pid = f"user:{name}"
        self.s.x("INSERT OR REPLACE INTO principals VALUES (?,?,?,?,?,?,?,0)",
                 (pid, "human", name, dumps(roles), dumps(scopes or ["org", pid]),
                  hashlib.sha256(token.encode()).hexdigest(), int(time.time())))
        self.j.append("principal_added", actor="admin", subject=pid, roles=roles)
        return token

    def user(self, token: str | None) -> dict | None:
        if not token:
            return None
        r = self.s.one("SELECT * FROM principals WHERE token_hash=? AND disabled=0",
                       (hashlib.sha256(token.encode()).hexdigest(),))
        if r:
            r["roles"], r["scopes"] = json.loads(r["roles"]), json.loads(r["scopes"])
            r["perms"] = sorted({p for role in r["roles"] for p in self.policy["humans"].get(role, [])})
        return r

    def can(self, user: dict | None, perm: str) -> bool:
        return bool(user) and perm in user["perms"]

    # agents: signed, short-lived, per-run grants
    def grant(self, agent: str, run_id: str | None, tools: list[str] | None = None, ttl: int | None = None) -> str:
        allowed = [t for t in self.policy["agents"].get(agent, []) if t not in self.policy["never_agents"]]
        tools = [t for t in (tools or allowed) if t in allowed]
        gid = secrets.token_hex(8)
        exp = int(time.time()) + (ttl or self.policy["grant_ttl_s"])
        self.s.x("INSERT INTO grants VALUES (?,?,?,?,?,?,0,0)",
                 (gid, f"agent:{agent}", run_id, dumps(tools), exp, self.policy["grant_budget"]))
        payload = base64.urlsafe_b64encode(dumps({"g": gid, "a": agent, "r": run_id, "x": exp}).encode()).decode()
        sig = hmac.new(self.key, payload.encode(), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def check(self, token: str) -> tuple[dict | None, str | None]:
        try:
            payload, sig = token.rsplit(".", 1)
        except (ValueError, AttributeError):
            return None, "malformed grant"
        if not hmac.compare_digest(sig, hmac.new(self.key, payload.encode(), hashlib.sha256).hexdigest()):
            return None, "bad grant signature"
        claims = json.loads(base64.urlsafe_b64decode(payload))
        g = self.s.one("SELECT * FROM grants WHERE id=?", (claims["g"],))
        if not g or g["revoked"]:
            return None, "grant revoked"
        if g["expires"] < time.time():
            return None, "grant expired"
        g["tools"] = json.loads(g["tools"])
        g["agent"] = claims["a"]
        return g, None

    def revoke_run(self, run_id: str) -> int:
        return self.s.x("UPDATE grants SET revoked=1 WHERE run_id=?", (run_id,))

    # event-stream tickets: EventSource cannot send headers, and a long-lived
    # bearer token in a URL leaks into logs, history and proxies.
    def stream_ticket(self, user: dict, ttl: int = 60) -> str:
        t = "tws_" + secrets.token_urlsafe(24)
        self.s.x("DELETE FROM stream_tickets WHERE expires < ?", (time.time(),))
        self.s.x("INSERT INTO stream_tickets VALUES (?,?,?)",
                 (hashlib.sha256(t.encode()).hexdigest(), user["id"], time.time() + ttl))
        return t

    def redeem_ticket(self, ticket: str | None) -> dict | None:
        """Single use: the ticket is deleted as it is redeemed."""
        if not ticket:
            return None
        h = hashlib.sha256(ticket.encode()).hexdigest()
        with self.s.tx() as db:
            r = db.execute("SELECT principal, expires FROM stream_tickets WHERE hash=?", (h,)).fetchone()
            db.execute("DELETE FROM stream_tickets WHERE hash=?", (h,))
        if not r or r[1] < time.time():
            return None
        u = self.s.one("SELECT * FROM principals WHERE id=? AND disabled=0", (r[0],))
        if u:
            u["roles"], u["scopes"] = json.loads(u["roles"]), json.loads(u["scopes"])
            u["perms"] = sorted({p for role in u["roles"] for p in self.policy["humans"].get(role, [])})
        return u

    def rate_ok(self, principal: str, per_minute: int) -> bool:
        """Persistent rate limit shared by every process using this store."""
        minute = int(time.time() // 60)
        with self.s.tx() as db:
            db.execute("DELETE FROM rate WHERE minute < ?", (minute - 1,))
            db.execute("INSERT INTO rate VALUES (?,?,1) ON CONFLICT(principal, minute) DO UPDATE SET n = n + 1",
                       (principal, minute))
            n = db.execute("SELECT n FROM rate WHERE principal=? AND minute=?", (principal, minute)).fetchone()[0]
        return n <= per_minute


# ---------------------------------------------------------------- gateway ---
@dataclass
class Call:
    ok: bool
    result: object = None
    error: str | None = None
    denied: bool = False
    untrusted: bool = False
    flags: list = field(default_factory=list)
    ms: float = 0.0
    unknown: bool = False      # a write timed out: its effect may or may not have happened
    unknown: bool = False      # a write timed out: it may or may not have happened


class Gateway:
    def __init__(self, store: Store, journal: Journal, identity: Identity, registry, telemetry=None):
        self.s, self.j, self.ident, self.reg, self.tel = store, journal, identity, registry, telemetry

    def killed(self) -> bool:
        return self.s.meta("kill_switch") == "1"

    def deny(self, why: str, agent: str, tool: str, run: str | None, trace=None) -> Call:
        self.j.append("policy_denied", actor=f"agent:{agent}", run=run, trace=trace, subject=tool, reason=why)
        return Call(False, error=why, denied=True)

    def invoke(self, token: str, tool: str, args: dict, ctx, approved: bool = False, span_parent=None) -> Call:
        g, err = self.ident.check(token)
        agent = g["agent"] if g else "?"
        run = getattr(ctx, "run_id", None)
        trace = getattr(ctx, "trace_id", None)
        if self.killed():
            return self.deny("kill switch engaged", agent, tool, run, trace)
        if err:
            return self.deny(err, agent, tool, run, trace)
        if g["run_id"] and g["run_id"] != run:
            return self.deny("grant belongs to another run", agent, tool, run, trace)
        skill = self.reg.get(tool)
        if skill is None:
            return self.deny("unknown tool", agent, tool, run, trace)
        if tool in self.ident.policy["never_agents"] or tool not in g["tools"]:
            return self.deny(f"tool not in {agent}'s grant", agent, tool, run, trace)
        if tool in self.ident.policy["approval_required"] and not approved:
            return self.deny("needs human approval", agent, tool, run, trace)
        bad = schema.errors(args, skill.input)
        if bad:
            return self.deny("invalid input: " + "; ".join(bad[:5]), agent, tool, run, trace)
        if not self.ident.rate_ok(f"agent:{agent}", self.ident.policy["rate_per_minute"]):
            return self.deny("rate limit", agent, tool, run, trace)
        if self.s.x("UPDATE grants SET used=used+1 WHERE id=? AND used < budget", (g["id"],)) == 0:
            return self.deny("grant budget exhausted", agent, tool, run, trace)

        span = self.tel.start(f"execute_tool {tool}", trace, span_parent,
                              {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool,
                               "gen_ai.agent.name": agent, "twig.run_id": run}) if self.tel else None
        t0 = time.monotonic()
        box: dict = {}
        cancel = threading.Event()
        if ctx is not None:
            try:
                ctx.cancel = cancel          # skills check it right before any side effect
            except AttributeError:
                pass
        timed_out = threading.Event()
        settle = threading.Lock()     # makes "finished" vs "timed out" a single decision

        def work():
            try:
                r = skill.fn(ctx, args)
                with settle:
                    box["r"] = r
                    late = timed_out.is_set()
            except Exception as e:  # noqa: BLE001 - every failure is reported, none is swallowed
                with settle:
                    box["e"] = f"{type(e).__name__}: {e}"
                    late = timed_out.is_set()
            if late:
                # The caller already gave up. Make the late completion visible
                # instead of letting it vanish: the engine reconciles before retrying.
                self.j.append("late_completion", actor=f"agent:{agent}", run=run, trace=trace, subject=tool,
                              ok="e" not in box, error=box.get("e"), write=skill.write)
        th = threading.Thread(target=work, daemon=True)
        th.start()
        th.join(skill.timeout_s)
        ms = (time.monotonic() - t0) * 1000
        with settle:
            gave_up = "r" not in box and "e" not in box
            if gave_up:
                timed_out.set()
        if gave_up:
            cancel.set()
            res = Call(False, error=f"timeout after {skill.timeout_s}s" +
                       ("; outcome unknown, reconcile with the target before any retry" if skill.write else ""), ms=ms)
            res.unknown = skill.write
        elif "e" in box:
            res = Call(False, error=box["e"], ms=ms)
        else:
            out = redact(box.get("r"))
            bad = schema.errors(out, skill.output)
            if bad:
                res = Call(False, error="output failed schema: " + "; ".join(bad[:3]), ms=ms)
            else:
                flags = injection_flags(out) if skill.untrusted_output else []
                res = Call(True, out, untrusted=skill.untrusted_output, flags=flags, ms=ms)
        if self.tel:
            self.tel.end(span, "OK" if res.ok else "ERROR", {"twig.ms": round(ms, 2), "error.type": res.error})
        self.j.append("tool_call", actor=f"agent:{agent}", run=run, trace=trace, subject=tool, ok=res.ok,
                      error=res.error, ms=round(ms, 1), args_sha256=hashlib.sha256(dumps(args).encode()).hexdigest()[:16],
                      write=skill.write, approved=approved, injection_flags=res.flags or None)
        return res
