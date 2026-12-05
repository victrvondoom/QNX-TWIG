"""Wires the whole system together around one store. Use `System()` from the
CLI, the web server, the MCP server and tests alike."""
from __future__ import annotations

import hashlib
import json
import os
import time

from .datasets import Datasets
from .journal import Journal
from .kg import KG
from .memory import Memory
from .security import Gateway, Identity, load_policy
from .skills import Registry, builtin
from .store import HOME, Store, now
from .target import Target, local_runner, ssh_runner
from .telemetry import Telemetry
from .ui import Composer
from .workflow import Engine

DEFAULT_CAPS = {"run.question": True, "run.status": True, "run.investigate": True, "run.debt": True,
                "run.experiment": True, "run.rollout": True, "run.reproduce": True, "ui.voice": True, "ui.graph": True,
                "ui.collaboration": True}


class Capabilities:
    """Per-org, per-role and per-user capabilities with deterministic percentage
    rollout. Most specific scope wins: user, then role, then org."""

    def __init__(self, store: Store, journal: Journal):
        self.s, self.j = store, journal

    def enabled(self, name: str, user: dict | None) -> bool:
        scopes = ([user["id"]] + [f"role:{r}" for r in user.get("roles", [])] if user else []) + ["org"]
        for sc in scopes:
            r = self.s.one("SELECT * FROM capabilities WHERE name=? AND scope=?", (name, sc))
            if r:
                if not r["enabled"]:
                    return False
                if r["percent"] >= 100:
                    return True
                h = int(hashlib.sha256(f"{name}|{user['id'] if user else ''}".encode()).hexdigest()[:8], 16) % 100
                return h < r["percent"]
        return DEFAULT_CAPS.get(name, False)

    def set(self, name: str, scope: str, enabled: bool, percent: int = 100, by: str = "admin") -> dict:
        self.s.x("INSERT OR REPLACE INTO capabilities VALUES (?,?,?,?,?,?)", (name, scope, int(enabled), percent, now(), by))
        self.j.append("capability_set", actor=by, subject=name, scope=scope, enabled=enabled, percent=percent)
        return {"name": name, "scope": scope, "enabled": enabled, "percent": percent}

    def all(self, user: dict | None) -> dict:
        names = set(DEFAULT_CAPS) | {r["name"] for r in self.s.q("SELECT DISTINCT name FROM capabilities")}
        return {n: self.enabled(n, user) for n in sorted(names)}


def record_anchor(store: Store, journal: Journal, device: str, led: dict) -> dict | None:
    """Record a target ledger head the host observed (from `twigctl status`
    and every command reply). The anchor goes into the host's own hash-
    chained journal, so truncating or rewriting twigd's events.jsonl after
    the fact is detectable: `twig verify FILE --device D` checks the file
    still contains every anchored head (ledger.contains). Used by the
    console and workflows (System.anchor) and by the direct CLI."""
    try:
        seq, head = int(led.get("seq") or 0), str(led.get("head") or "")
    except (TypeError, ValueError):
        return None
    if not seq or len(head) != 64:
        return None
    last = store.one("SELECT seq, head FROM anchors WHERE device=? ORDER BY id DESC LIMIT 1", (device,))
    if last and last["seq"] == seq and last["head"] == head:
        return None
    e = journal.append("ledger_anchor", actor="host", subject=device, seq=seq, head=head,
                       restarted=bool(last and seq < last["seq"]))
    store.x("INSERT INTO anchors (device, seq, head, t, journal_seq) VALUES (?,?,?,?,?)",
            (device, seq, head, time.time(), (e or {}).get("seq")))
    return {"device": device, "seq": seq, "head": head}


class System:
    def __init__(self, db: str | None = None, devices: dict | None = None, llm=None, use_llm: bool | None = None,
                 memory_path: str | None = None, sources: list[str] | None = None, policy: dict | None = None,
                 datasets_root: str | None = None):
        self.store = Store(db)
        self.journal = Journal(self.store)
        self.telemetry = Telemetry(self.store)
        self.identity = Identity(self.store, self.journal, policy or load_policy())
        self.registry = builtin(Registry())
        self.plugins = self.registry.load_plugins()
        self.gateway = Gateway(self.store, self.journal, self.identity, self.registry, self.telemetry)
        self.kg = KG(self.store, self.journal)
        self.datasets = Datasets(self.store, self.kg, datasets_root)
        self.memory = Memory(memory_path or os.path.join(os.path.dirname(self.store.path) if db != ":memory:" else HOME,
                                                         "memory.json"))
        self.caps = Capabilities(self.store, self.journal)
        self.engine = Engine(self)
        self.ui = Composer(self)
        from .exchange import Exchange
        self.exchange = Exchange(self)
        from .geo import Geo
        self.geo = Geo(self.store, self.journal)
        from .assistant import Assistant
        self.assistant = Assistant(self)
        self._llm = llm
        self.use_llm = use_llm if use_llm is not None else bool(
            os.environ.get("SARVAM_API_KEY") or os.environ.get("TWIG_LLM_KEY") or os.environ.get("TWIG_USE_LLM"))
        self.sources = sources or []
        self.devices: dict[str, Target] = dict(devices or {})
        if not self.devices:
            fleet = os.environ.get("TWIG_FLEET")
            if fleet and os.path.exists(fleet):
                from .rollout import load_fleet
                for d in load_fleet(fleet, self._make_target):
                    self.devices[d.name] = d.target
            elif os.environ.get("TWIG_TARGET"):
                self.devices["default"] = self._make_target(os.environ["TWIG_TARGET"])
        for name, t in self.devices.items():
            self.kg.entity("device", name)
            if isinstance(t, Target):
                t.on_ledger = (lambda led, n=name: self.anchor(n, led))

    @staticmethod
    def _make_target(host: str) -> Target:
        bindir = os.environ.get("TWIG_BINDIR", "/tmp/twig")
        return Target(local_runner() if host == "local" else ssh_runner(host), bindir)

    def anchor(self, device: str, led: dict) -> dict | None:
        return record_anchor(self.store, self.journal, device, led)

    def anchors(self, device: str) -> list[dict]:
        return self.store.q("SELECT seq, head, t, journal_seq FROM anchors WHERE device=? ORDER BY id", (device,))

    def device(self, name: str) -> Target:
        if name == "default" and "default" not in self.devices and len(self.devices) >= 1:
            return next(iter(self.devices.values()))
        if name not in self.devices:
            raise KeyError(f"unknown device {name!r}; configure TWIG_FLEET or TWIG_TARGET")
        return self.devices[name]

    def llm(self):
        if self._llm is None:
            from .llm import ChatLLM
            self._llm = ChatLLM()
        return self._llm

    def scopes_of(self, principal: str) -> list[str]:
        r = self.store.one("SELECT scopes FROM principals WHERE id=?", (principal,))
        return json.loads(r["scopes"]) if r else ["org"]

    def procedure_version(self, kind: str) -> str:
        return f"{kind}@1"

    def known(self) -> dict:
        flags: dict[str, list] = {}
        for r in self.store.q("SELECT k, v FROM meta WHERE k LIKE 'catalog:%'"):
            try:
                for f in json.loads(r["v"]).get("flags", []):
                    flags.setdefault(f["key"], [])
                    flags[f["key"]] = sorted(set(flags[f["key"]]) | set(f.get("variants") or []))
            except ValueError:
                continue
        for e in self.store.q("SELECT name FROM entities WHERE type='variant'"):
            k, _, v = e["name"].partition("=")
            flags.setdefault(k, [])
            if v and v not in flags[k]:
                flags[k].append(v)
        return {"flags": flags, "devices": list(self.devices) or ["default"]}

    def metrics(self) -> dict:
        q = self.store.q
        runs = {r["state"]: r["n"] for r in q("SELECT state, COUNT(*) n FROM runs GROUP BY state")}
        done = runs.get("succeeded", 0) + runs.get("failed", 0)
        tools = q("SELECT subject, COUNT(*) n, SUM(json_extract(prefix || '}', '$.ok')) ok, "
                  "AVG(json_extract(prefix || '}', '$.ms')) ms FROM journal WHERE kind='tool_call' GROUP BY subject")
        return {
            "runs": runs,
            "task_completion_rate": round(runs.get("succeeded", 0) / done, 3) if done else None,
            "steps": {r["state"]: r["n"] for r in q("SELECT state, COUNT(*) n FROM steps GROUP BY state")},
            "retries": q("SELECT COALESCE(SUM(attempts - 1), 0) n FROM steps WHERE attempts > 1")[0]["n"],
            "dead_letters": q("SELECT COUNT(*) n FROM dlq")[0]["n"],
            "policy_denials": q("SELECT COUNT(*) n FROM journal WHERE kind='policy_denied'")[0]["n"],
            "injection_suspected": q("SELECT COUNT(*) n FROM journal WHERE kind='injection_suspected'")[0]["n"],
            "human_interventions": q("SELECT COUNT(*) n FROM approvals WHERE state IN ('approved','rejected')")[0]["n"],
            "approvals_pending": q("SELECT COUNT(*) n FROM approvals WHERE state='pending'")[0]["n"],
            "tools": [{"tool": t["subject"], "calls": t["n"], "ok": t["ok"] or 0, "avg_ms": round(t["ms"] or 0, 1)}
                      for t in tools],
            "llm_usage": getattr(self._llm, "usage", None),
            "kg": {"entities": q("SELECT COUNT(*) n FROM entities")[0]["n"],
                   "facts_current": q("SELECT COUNT(*) n FROM edges WHERE invalid_at IS NULL AND expired_at IS NULL")[0]["n"],
                   "facts_total": q("SELECT COUNT(*) n FROM edges")[0]["n"]},
            "datasets": q("SELECT id, device, quality, events FROM datasets ORDER BY retrieved DESC LIMIT 10"),
            "journal": self.store.one("SELECT COUNT(*) n, MAX(seq) last FROM journal"),
        }


