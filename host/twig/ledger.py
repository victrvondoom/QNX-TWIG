"""Verify twigd's hash-chained event ledger (see target/twigd/twigd.c ev()).

Each line is  PREFIX,"h":"<64 hex>"}  where h = SHA-256(prev_h || PREFIX).
A "ledger" event starts a new chain with prev_h = 64 zeros (one per twigd
start). Any edited, inserted, reordered or deleted line breaks the chain from
that point on; truncating the tail is detectable only against an h recorded
elsewhere (pass --head)."""
from __future__ import annotations

import hashlib
import json

ZERO = "0" * 64
SUFFIX_LEN = len(',"h":"') + 64 + len('"}')


def verify(lines, head: str | None = None, seq: int | None = None) -> dict:
    """`head`/`seq`: the chain head and event count recorded elsewhere (e.g.
    by the host from `twigctl status`, see Journal anchors). Lines written by
    twigd >= 0.2 carry "seq"; when present it must count 0, 1, 2... per chain."""
    prev, chains, n, last, want_seq, last_seq = None, 0, 0, None, None, None
    for i, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if not line:
            continue
        if len(line) < SUFFIX_LEN or line[-SUFFIX_LEN:-66] != ',"h":"' or not line.endswith('"}'):
            return {"ok": False, "line": i, "error": "missing or malformed h"}
        prefix, h = line[:-SUFFIX_LEN], line[-66:-2]
        try:
            obj = json.loads(line)
        except ValueError:
            return {"ok": False, "line": i, "error": "not JSON"}
        starts = obj.get("ev") == "ledger"
        if starts:
            prev, chains, want_seq = ZERO, chains + 1, 0
        elif prev is None:
            return {"ok": False, "line": i, "error": "event before any ledger start"}
        if "seq" in obj:
            if want_seq is not None and obj["seq"] != want_seq:
                return {"ok": False, "line": i, "error": f"sequence gap: seq {obj['seq']}, expected {want_seq}"}
            want_seq, last_seq = obj["seq"] + 1, obj["seq"]
        else:
            want_seq = None
        want = hashlib.sha256((prev + prefix).encode()).hexdigest()
        if want != h:
            return {"ok": False, "line": i, "error": "hash mismatch: line edited, inserted, reordered, or a predecessor removed"}
        prev, n, last = h, n + 1, h
    if head and head != last:
        # an anchor taken earlier must still be on the chain (the log may have grown since)
        return {"ok": False, "line": None, "error": "chain head differs from --head: log truncated or replaced", "head": last}
    if seq is not None and (last_seq is None or last_seq + 1 < seq):
        return {"ok": False, "line": None, "error": f"log has {0 if last_seq is None else last_seq + 1} events, "
                f"anchor recorded {seq}: tail truncated", "head": last}
    return {"ok": True, "events": n, "chains": chains, "head": last, "seq": last_seq}


def contains(lines, head: str) -> bool:
    """True if `head` (an anchor recorded earlier) is the h of some line: the log
    grew after the anchor was taken but the anchored prefix is intact."""
    return any(raw.rstrip("\n").endswith(f'"h":"{head}"}}') for raw in lines)


def chain(events: list[str]) -> list[str]:
    """Build a valid ledger from event bodies (same rule as twigd); for tests."""
    out, prev = [], ZERO
    for body in events:
        prefix = "{" + body
        prev = hashlib.sha256((prev + prefix).encode()).hexdigest()
        out.append(f'{prefix},"h":"{prev}"}}')
    return out


class AuditLog:
    """Host-side append-only log using the same chain rule as twigd, so
    `twig verify` checks host decisions (rollouts, MCP tool calls, approvals)
    exactly like target events."""

    def __init__(self, path: str):
        self.path = path
        self.prev = None
        try:
            with open(path, encoding="utf-8") as f:
                r = verify(f)
            if not r["ok"]:
                raise ValueError(f"{path}: audit log fails verification at line {r['line']}: {r['error']}")
            self.prev = r["head"]
        except FileNotFoundError:
            pass

    def append(self, ev: str, **fields) -> str:
        if self.prev is None:
            self.prev = ZERO
            self._write("ledger", alg="sha256-chain", host=True)
        return self._write(ev, **fields)

    def _write(self, ev: str, **fields) -> str:
        import os
        import time
        body = json.dumps({"t": time.time_ns(), "ev": ev, **fields}, separators=(",", ":"), ensure_ascii=False)
        prefix = body[:-1]  # drop the closing brace
        h = hashlib.sha256(((ZERO if ev == "ledger" else self.prev) + prefix).encode()).hexdigest()
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(f'{prefix},"h":"{h}"}}\n')
        self.prev = h
        return h
