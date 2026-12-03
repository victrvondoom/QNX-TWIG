"""Experiment-driven, human-approved progressive rollout across a fleet of
QNX targets, with automatic fleet-wide rollback.

1. Gate: experiment memory must say the change is PROVEN (no guardrail trip
   and no KEEP_CONTROL anywhere), unless --force, which is audited.
2. Stages (e.g. 1 device, 25 %, 100 %), each approved by a person.
3. Each device's twigd still enforces its schema, latch and deadline
   guardrail. The host only watches: if any device's flag no longer holds the
   new value after the soak (twigd rolled it back), or its app disappeared,
   every device already changed is put back to the control value.
4. Every decision goes to a hash-chained audit log (`twig verify` checks it)."""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass
from typing import Callable

from .ledger import AuditLog
from .memory import Memory
from .target import Target, TwigError, resolve_value


@dataclass
class Device:
    name: str
    target: Target


def load_fleet(path: str, make_target: Callable[[str], Target]) -> list[Device]:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        rows = json.loads(text)["devices"]
    except ValueError:
        rows = [{"name": ln.split()[0], "target": ln.split()[-1]} for ln in text.splitlines()
                if ln.strip() and not ln.startswith("#")]
    return [Device(r["name"], make_target(r["target"])) for r in rows]


def order(devices: list[Device], seed: str) -> list[Device]:
    return sorted(devices, key=lambda d: hashlib.sha256(f"{seed}|{d.name}".encode()).hexdigest())


def _flag(t: Target, key: str) -> dict | None:
    return next((f for f in t.flags().get("flags", []) if f["key"] == key), None)


def rollout(devices: list[Device], key: str, value, control=None, stages=(1, 25, 100), soak_s: float = 30.0,
            memory: Memory | None = None, audit: AuditLog | None = None,
            approve: Callable[[dict], bool] = lambda s: False, force: bool = False,
            sleep: Callable[[float], None] = time.sleep) -> dict:
    audit = audit or AuditLog("rollout-audit.jsonl")
    devs = order(devices, f"{key}={value}")
    ref = _flag(devs[0].target, key) if devs else None
    if not ref:
        return {"ok": False, "error": f"flag {key!r} not found on {devs[0].name if devs else 'an empty fleet'}"}
    new = resolve_value(ref, value)
    old = resolve_value(ref, control) if control is not None else ref["value"]
    if new is None or old is None:
        return {"ok": False, "error": "value outside the flag's declared schema"}
    dec = (memory or Memory()).decision(key, new)
    audit.append("rollout_begin", key=key, value=new, control=old, devices=[d.name for d in devs],
                 stages=list(stages), gate=dec["state"], forced=force)
    if dec["state"] != "PROVEN" and not force:
        audit.append("rollout_refused", key=key, reason=f"evidence is {dec['state']}")
        return {"ok": False, "error": f"evidence for {key}={value} is {dec['state']}; run an experiment first "
                f"(or --force, which is audited)", "decision": dec}
    done: list[Device] = []
    for pct in stages:
        upto = max(1, math.ceil(len(devs) * pct / 100))
        batch = [d for d in devs[:upto] if d not in done]
        if not batch:
            continue
        stage = {"key": key, "value": new, "percent": pct, "devices": [d.name for d in batch],
                 "already": [d.name for d in done], "evidence": dec}
        if not approve(stage):
            audit.append("stage_declined", **{k: stage[k] for k in ("percent", "devices")})
            return {"ok": False, "stopped": "approval declined", "changed": [d.name for d in done]}
        audit.append("stage_approved", percent=pct, devices=stage["devices"])
        failures = []
        for d in batch:
            try:
                d.target.set(key, new)
                done.append(d)
                audit.append("device_set", device=d.name, key=key, value=new)
            except TwigError as e:
                failures.append({"device": d.name, "reason": "; ".join(e.reasons)})
        if not failures:
            sleep(soak_s)
            for d in batch:
                if d not in done:
                    continue
                try:
                    f = _flag(d.target, key)
                except TwigError as e:
                    failures.append({"device": d.name, "reason": f"unreachable: {e}"})
                    continue
                if not f or f.get("owners", 1) == 0:
                    failures.append({"device": d.name, "reason": "app no longer registered"})
                elif f["value"] != new:
                    failures.append({"device": d.name, "reason": f"twigd rolled {key} back to {f['value']} "
                                     "(on-target guardrail)"})
        if failures:
            audit.append("stage_failed", percent=pct, failures=failures)
            reverted = []
            for d in done:
                try:
                    d.target.set(key, old)
                    reverted.append(d.name)
                except TwigError as e:
                    audit.append("revert_failed", device=d.name, reason="; ".join(e.reasons))
            audit.append("rollout_reverted", devices=reverted, key=key, value=old)
            return {"ok": False, "failed_stage": pct, "failures": failures, "reverted": reverted,
                    "audit_head": audit.prev}
        audit.append("stage_healthy", percent=pct, devices=stage["devices"])
    audit.append("rollout_complete", key=key, value=new, devices=[d.name for d in done])
    return {"ok": True, "key": key, "value": new, "devices": [d.name for d in done], "audit_head": audit.prev}
