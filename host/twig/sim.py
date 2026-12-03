"""Simulated QNX target (twigctl JSON protocol + a hash-chained events.jsonl
served over `cat`). It exists so workflows, evaluations and the UI can be
exercised without QNX hardware. It is a test double: nothing it produces is a
measurement, and the CLI labels every run against it as simulated."""
import json
import random

from . import ledger

CATALOG = [
    {"key": "filter", "type": "enum", "value": 0, "default": 0, "owners": 1, "variants": ["ema", "kalman", "particle"]},
    {"key": "pf_particles", "type": "int", "value": 1000, "default": 1000, "owners": 1, "min": 64, "max": 50000},
    {"key": "gate", "type": "bool", "value": 0, "default": 0, "owners": 1},
]


class FakeTwigctl:
    def __init__(self):
        self.flags = json.loads(json.dumps(CATALOG))
        self.calls = []
        self.latched = set()

    def _flag(self, k):
        return next((f for f in self.flags if f["key"] == k), None)

    def _val(self, f, s):
        from twig.target import resolve_value
        return resolve_value(f, s)

    def __call__(self, argv):
        args = list(argv[1:])
        self.calls.append(args)
        cmd = args[0]
        if cmd == "flags":
            return json.dumps({"ok": True, "gen": 1, "flags": self.flags}) + "\n"
        if cmd == "set":
            f = self._flag(args[1])
            v = self._val(f, args[2]) if f else None
            if v is None:
                return json.dumps({"ok": False, "reasons": ["value outside declared schema"]})
            if (f["key"], v) in self.latched:
                return json.dumps({"ok": False, "reasons": ["value tripped the guardrail earlier; clear it first"]})
            f["value"] = v
            return json.dumps({"ok": True, "gen": 2})
        if cmd in ("validate", "start"):
            kv = dict(a.split("=", 1) for a in args[4:])
            reasons = []
            f = self._flag(args[1])
            if not f:
                reasons.append(f"unknown flag '{args[1]}'")
            if int(kv.get("blocks", 20)) % 2:
                reasons.append("blocks must be even, 2..200")
            if int(kv.get("block_ms", 500)) < 200:
                reasons.append("sensorfuse: block shorter than 2 telemetry windows (200 ms)")
            if int(kv.get("guard", 3)) < 1:
                reasons.append("guardrail cannot be disabled (guard_misses >= 1)")
            out = {"ok": not reasons, "gen": 1, "exp": {"state": "running" if cmd == "start" and not reasons else "idle"}}
            if reasons:
                out["reasons"] = reasons
            return json.dumps(out)
        return json.dumps({"ok": True, "gen": 1, "exp": {"state": "idle"}})


class SimTwigd(FakeTwigctl):
    def __init__(self, gain=-5.0, polls=2, seed=1, inject=None, rollback_on=None):
        super().__init__()
        self.gain, self.polls, self.seed, self.inject = gain, polls, seed, inject
        self.rollback_on = rollback_on      # (key, value): twigd rolls it back after a set
        self.exp, self.status_calls, self.events = None, 0, [{"t": 1, "ev": "twigd_start", "version": "sim", "name": "twig", "pid": 1},
                                                             {"t": 2, "ev": "client", "state": "up", "app": inject or "sensorfuse",
                                                              "pid": 9, "slot": 0, "budget_ns": 1500000}]
        self.starts = 0

    def __call__(self, argv):
        if argv[0] == "cat":
            return "\n".join(self._ledger()) + "\n"
        args = list(argv[1:])
        if args[0] == "abort":
            # like twigd: an ID-bound abort refuses unless that experiment runs
            running = self.exp and not self._finished()
            if len(args) > 1 and (not running or args[1] != self.exp["id"]):
                return json.dumps({"ok": False, "error": f"experiment '{args[1]}' is not the running one"})
            if running:
                self.events.append({"t": 50, "ev": "abort", "id": self.exp["id"]})
                self.events.append({"t": 51, "ev": "exp_end", "id": self.exp["id"], "state": "aborted",
                                    "reason": "aborted by operator", "trips": 0})
            return json.dumps({"ok": True, "gen": 2, "exp": {"id": (self.exp or {}).get("id", ""),
                                                              "state": "aborted" if running else "idle"}})
        if args[0] == "clients":
            return json.dumps({"ok": True, "clients": [{"slot": 0, "app": self.inject or "sensorfuse", "pid": 9,
                                                        "period_ns": 2000000, "budget_ns": 1500000, "window_cycles": 50}]})
        if args[0] == "start":
            out = json.loads(super().__call__(argv))
            if out["ok"]:
                kv = dict(a.split("=", 1) for a in args[4:])
                f = self._flag(args[1])
                c, t = self._val(f, args[2]), self._val(f, args[3])
                self.exp = {"id": kv.get("id", "exp"), "key": args[1], "c": c, "t": t, "blocks": int(kv.get("blocks", 20))}
                self.starts += 1
                self.status_calls = 0
                out["exp"] = {"id": self.exp["id"], "state": "running", "block": 0, "blocks": self.exp["blocks"], "trips": 0}
            return json.dumps(out)
        if args[0] == "status":
            lines = self._ledger()
            led = {"seq": len(lines) - 1, "head": json.loads(lines[-1])["h"]}
            if not self.exp:
                return json.dumps({"ok": True, "gen": 1, "exp": {"id": "", "state": "idle"}, "ledger": led})
            self.status_calls += 1
            done = self.status_calls > self.polls
            if done and not any(e.get("ev") == "exp_end" and e["id"] == self.exp["id"] for e in self.events):
                self._emit_experiment()
            return json.dumps({"ok": True, "gen": 2, "exp": {"id": self.exp["id"], "state": "done" if done else "running",
                                                              "block": self.exp["blocks"] if done else 3,
                                                              "blocks": self.exp["blocks"], "trips": 0},
                               "ledger": led})
        out = super().__call__(argv)
        if args[0] == "set" and self.rollback_on and json.loads(out)["ok"]:
            f = self._flag(args[1])
            if (args[1], self._val(f, args[2])) == self.rollback_on:
                self._pending_rollback = args[1]
        if args[0] == "flags" and getattr(self, "_pending_rollback", None):
            f = self._flag(self._pending_rollback)
            f["value"] = f["default"]
            self.latched.add(self.rollback_on)
            self.events.append({"t": 9, "ev": "rollback", "app": "sensorfuse", "key": f["key"], "from": self.rollback_on[1],
                                "to": f["default"], "window_misses": 4, "window_cycles": 50, "mode": "reactive"})
            self._pending_rollback = None
            out = super().__call__(argv)
        return out

    def _ledger(self) -> list[str]:
        body = [json.dumps({"ev": "ledger", "alg": "sha256-chain", "pid": 1}, separators=(",", ":"))[1:-1]]
        body += [json.dumps(e, separators=(",", ":"))[1:-1] for e in self.events]
        return ledger.chain(body)

    def _finished(self) -> bool:
        return any(e.get("ev") == "exp_end" and e.get("id") == self.exp["id"] for e in self.events)

    def _emit_experiment(self):
        x, rng = self.exp, random.Random(self.seed)
        f = self._flag(x["key"])
        names = f.get("variants") or []
        nm = lambda v: names[v] if f["type"] == "enum" and 0 <= v < len(names) else v  # noqa: E731
        self.events.append({"t": 10, "ev": "exp_start", "id": x["id"], "key": x["key"], "control": x["c"],
                            "treatment": x["t"], "control_name": nm(x["c"]), "treatment_name": nm(x["t"]),
                            "blocks": x["blocks"]})
        for i in range(x["blocks"]):
            arm = "C" if i % 2 == 0 else "T"
            m = 10 + (self.gain if arm == "T" else 0) + rng.gauss(0, .3)
            self.events.append({"t": 11 + i, "ev": "block", "id": x["id"], "block": i, "arm": arm, "cycles": 200,
                                "misses": 0, "mean_ns": 200000, "p50_ns": 200000, "p99_ns": 400000, "max_ns": 400000,
                                "metric_mean": m, "metric_var": 1.0, "metric_n": 200, "washout_cycles": 25, "partial": 0})
        self.events.append({"t": 99, "ev": "exp_end", "id": x["id"], "state": "done", "reason": "", "trips": 0})
