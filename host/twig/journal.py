"""The shared event model: one append-only, hash-chained journal that every
part of the system writes to (users, agents, tools, approvals, workflows,
datasets, policy decisions). Same chain rule as twigd's on-target ledger, so
`twig verify` checks host and target evidence identically.

Event = {t, ev, actor, run, trace, subject, ...fields}."""
from __future__ import annotations

import hashlib
import threading
import time

from . import ledger
from .store import Store, dumps

REDACT_KEYS = ("key", "token", "secret", "password", "authorization")


class Journal:
    def __init__(self, store: Store):
        self.s = store
        self.cv = threading.Condition()

    def append(self, kind: str, actor: str = "system", run: str | None = None, trace: str | None = None,
               subject: str | None = None, **fields) -> dict:
        with self.s.tx() as db:
            last = db.execute("SELECT h FROM journal ORDER BY seq DESC LIMIT 1").fetchone()
            prev = last[0] if last else None
            if prev is None:
                prev = self._write(db, ledger.ZERO, "ledger", "system", None, None, None, {"alg": "sha256-chain"})
            body = {k: v for k, v in (("actor", actor), ("run", run), ("trace", trace), ("subject", subject)) if v}
            body.update(fields)
            h = self._write(db, prev, kind, actor, run, trace, subject, body)
            seq = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        with self.cv:
            self.cv.notify_all()
        return {"seq": seq, "h": h, "kind": kind}

    @staticmethod
    def _write(db, prev, kind, actor, run, trace, subject, body) -> str:
        t = time.time_ns()
        prefix = dumps({"t": t, "ev": kind, **body})[:-1]
        h = hashlib.sha256((prev + prefix).encode()).hexdigest()
        db.execute("INSERT INTO journal (t, kind, actor, run_id, trace_id, subject, prefix, h) VALUES (?,?,?,?,?,?,?,?)",
                   (t, kind, actor, run, trace, subject, prefix, h))
        return h

    def lines(self, after: int = 0):
        for r in self.s.q("SELECT prefix, h FROM journal WHERE seq > ? ORDER BY seq", (after,)):
            yield f'{r["prefix"]},"h":"{r["h"]}"}}'

    def verify(self) -> dict:
        return ledger.verify(self.lines())

    def export(self, path: str) -> dict:
        with open(path, "w", encoding="utf-8") as f:
            for ln in self.lines():
                f.write(ln + "\n")
        return self.verify()

    def since(self, after: int = 0, run: str | None = None, limit: int = 500) -> list[dict]:
        import json
        sql = "SELECT seq, prefix, h FROM journal WHERE seq > ?" + (" AND run_id = ?" if run else "") + \
              " ORDER BY seq LIMIT ?"
        rows = self.s.q(sql, (after, run, limit) if run else (after, limit))
        return [{"seq": r["seq"], "h": r["h"], **json.loads(r["prefix"] + "}")} for r in rows]

    def recent(self, n: int = 1500) -> list[dict]:
        """The last n events, oldest first."""
        import json
        rows = self.s.q("SELECT seq, prefix, h FROM journal ORDER BY seq DESC LIMIT ?", (max(1, min(int(n), 5000)),))
        return [{"seq": r["seq"], "h": r["h"], **json.loads(r["prefix"] + "}")} for r in reversed(rows)]

    def wait(self, after: int, timeout: float = 15.0) -> bool:
        with self.cv:
            last = self.s.one("SELECT MAX(seq) m FROM journal")["m"] or 0
            if last > after:
                return True
            return self.cv.wait(timeout)
