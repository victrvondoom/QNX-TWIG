"""Transport to twigd on a QNX target.

Every command goes through the on-target `twigctl`, so the target stays the
single authority: the host never writes flag state itself. Over ssh by
default; locally when this code runs on the QNX target itself.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Sequence

Runner = Callable[[Sequence[str]], str]


class TwigError(RuntimeError):
    def __init__(self, message: str, reply: dict | None = None):
        super().__init__(message)
        self.reply = reply or {}

    @property
    def reasons(self) -> list[str]:
        return list(self.reply.get("reasons", [])) or [str(self)]


@dataclass
class Spec:
    """An experiment request. twigd's admission control is authoritative;
    `problems()` only catches obvious mistakes before a round trip."""
    key: str
    control: str
    treatment: str
    id: str = "exp"
    block_ms: int = 500
    blocks: int = 20
    washout: int = 25
    guard: int = 3
    seed: int = 1
    rationale: str = field(default="", compare=False)

    FIELDS = ("id", "block_ms", "blocks", "washout", "guard", "seed")

    def args(self) -> list[str]:
        return [self.key, str(self.control), str(self.treatment)] + \
               [f"{f}={getattr(self, f)}" for f in self.FIELDS]

    def problems(self, catalog: dict | None = None) -> list[str]:
        p = []
        if not re.fullmatch(r"[a-z0-9_.-]{1,23}", self.id or ""):
            p.append("id must be 1-23 chars of [a-z0-9_.-]")
        if str(self.control) == str(self.treatment):
            p.append("control equals treatment")
        if self.blocks < 2 or self.blocks % 2:
            p.append("blocks must be even and >= 2")
        if self.guard < 1:
            p.append("guard must be >= 1")
        if catalog is not None:
            flag = next((f for f in catalog.get("flags", []) if f["key"] == self.key), None)
            if not flag:
                p.append(f"unknown flag '{self.key}'")
            else:
                for v in (self.control, self.treatment):
                    if resolve_value(flag, v) is None:
                        p.append(f"{self.key}: value '{v}' outside declared schema")
        return p

    @classmethod
    def from_dict(cls, d: dict) -> "Spec":
        known = {k: d[k] for k in ("key", "control", "treatment", "id", "rationale") if k in d}
        for k in ("block_ms", "blocks", "washout", "guard", "seed"):
            if k in d:
                known[k] = int(d[k])
        for k in ("control", "treatment"):
            if isinstance(known.get(k), bool):
                known[k] = "true" if known[k] else "false"
            elif k in known:
                known[k] = str(known[k])
        return cls(**known)


def resolve_value(flag: dict, v) -> int | None:
    """Map a user/AI-supplied value onto the flag's declared schema."""
    s = str(v).strip().lower()
    t = flag.get("type")
    if t == "enum":
        variants = flag.get("variants", [])
        if s in variants:
            return variants.index(s)
    if t == "bool":
        if s in ("true", "on", "1", "yes"):
            return 1
        if s in ("false", "off", "0", "no"):
            return 0
        return None
    try:
        n = int(s)
    except ValueError:
        return None
    if t == "enum":
        return n if 0 <= n < len(flag.get("variants", [])) else None
    if t == "int":
        return n if flag.get("min", n) <= n <= flag.get("max", n) else None
    return None


def ssh_runner(host: str, ssh: Sequence[str] = ("ssh", "-o", "BatchMode=yes"),
               timeout: float = 30.0) -> Runner:
    def run(argv: Sequence[str]) -> str:
        cmd = list(ssh) + [host, " ".join(shlex.quote(a) for a in argv)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode not in (0, 1):
            raise TwigError(f"ssh failed ({r.returncode}): {r.stderr.strip()[:300]}")
        return r.stdout
    return run


def local_runner(timeout: float = 30.0) -> Runner:
    def run(argv: Sequence[str]) -> str:
        r = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)
        return r.stdout
    return run


class Target:
    def __init__(self, runner: Runner, bindir: str = "/tmp/twig"):
        self.run = runner
        self.bindir = bindir.rstrip("/")
        # Called with every reply that carries twigd's ledger {seq, head}; the
        # host records these as independent anchors of the target's log.
        self.on_ledger = None

    def ctl(self, *args: str, check: bool = True) -> dict:
        out = self.run([f"{self.bindir}/twigctl", *args])
        lines = [l for l in out.strip().splitlines() if l.startswith("{")]
        if not lines:
            raise TwigError(f"no reply from twigctl {' '.join(args)}: {out.strip()[:200]}")
        reply = json.loads(lines[-1])
        if self.on_ledger and isinstance(reply.get("ledger"), dict):
            self.on_ledger(reply["ledger"])
        if check and not reply.get("ok"):
            raise TwigError(reply.get("error") or "; ".join(reply.get("reasons", [])) or "rejected", reply)
        return reply

    def flags(self) -> dict:      return self.ctl("flags")
    def clients(self) -> dict:    return self.ctl("clients")
    def status(self) -> dict:     return self.ctl("status")
    def abort(self, exp_id: str | None = None) -> dict:
        """Abort; with exp_id, twigd refuses unless that experiment is the one
        running (a retried abort cannot stop a newer experiment)."""
        return self.ctl("abort", exp_id) if exp_id else self.ctl("abort")
    def clear(self, key: str) -> dict: return self.ctl("clear", key)
    def set(self, key: str, value) -> dict: return self.ctl("set", key, str(value))
    def config(self, key: str, value: int) -> dict: return self.ctl("config", key, str(value))

    def read_file(self, path: str) -> str:
        """Read a file on the target (e.g. twigd's events.jsonl) through the same transport."""
        if not re.fullmatch(r"/[A-Za-z0-9._/-]+", path) or ".." in path:
            raise TwigError(f"refusing to read {path!r}")
        return self.run(["cat", path])

    def validate(self, spec: Spec) -> dict:
        """Ask the on-target safety authority. Never raises on rejection."""
        return self.ctl("validate", *spec.args(), check=False)

    def start(self, spec: Spec) -> dict:
        return self.ctl("start", *spec.args())
