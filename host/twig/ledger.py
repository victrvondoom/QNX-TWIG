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


def verify(lines, head: str | None = None) -> dict:
    prev, chains, n, last = None, 0, 0, None
    for i, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if not line:
            continue
        if len(line) < SUFFIX_LEN or line[-SUFFIX_LEN:-66] != ',"h":"' or not line.endswith('"}'):
            return {"ok": False, "line": i, "error": "missing or malformed h"}
        prefix, h = line[:-SUFFIX_LEN], line[-66:-2]
        try:
            starts = json.loads(line).get("ev") == "ledger"
        except ValueError:
            return {"ok": False, "line": i, "error": "not JSON"}
        if starts:
            prev, chains = ZERO, chains + 1
        elif prev is None:
            return {"ok": False, "line": i, "error": "event before any ledger start"}
        want = hashlib.sha256((prev + prefix).encode()).hexdigest()
        if want != h:
            return {"ok": False, "line": i, "error": "hash mismatch: line edited, inserted, reordered, or a predecessor removed"}
        prev, n, last = h, n + 1, h
    if head and head != last:
        return {"ok": False, "line": None, "error": "chain head differs from --head: log truncated or replaced", "head": last}
    return {"ok": True, "events": n, "chains": chains, "head": last}


def chain(events: list[str]) -> list[str]:
    """Build a valid ledger from event bodies (same rule as twigd); for tests."""
    out, prev = [], ZERO
    for body in events:
        prefix = "{" + body
        prev = hashlib.sha256((prev + prefix).encode()).hexdigest()
        out.append(f'{prefix},"h":"{prev}"}}')
    return out
