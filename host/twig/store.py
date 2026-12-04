"""One durable store for the whole system (SQLite, WAL, stdlib).

Everything the INTENT → CONTEXT → PLAN → AUTHORIZE → EXECUTE → VERIFY →
PRESENT → LEARN loop touches lives here: the hash-chained journal, identities
and grants, the temporal knowledge graph, workflow runs and steps, approvals,
comments, spans, evaluations and capabilities. Schema changes are numbered,
additive migrations recorded in `meta.schema_version`."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time

HOME = os.environ.get("TWIG_HOME") or os.path.join(os.path.expanduser("~"), ".twig")

MIGRATIONS = [
    # 1: foundation
    """
    CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE journal (seq INTEGER PRIMARY KEY, t INTEGER NOT NULL, kind TEXT NOT NULL, actor TEXT,
        run_id TEXT, trace_id TEXT, subject TEXT, prefix TEXT NOT NULL, h TEXT NOT NULL);
    CREATE INDEX journal_run ON journal(run_id);
    CREATE TABLE principals (id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, roles TEXT NOT NULL,
        scopes TEXT NOT NULL, token_hash TEXT, created INTEGER NOT NULL, disabled INTEGER DEFAULT 0);
    CREATE TABLE grants (id TEXT PRIMARY KEY, principal TEXT NOT NULL, run_id TEXT, tools TEXT NOT NULL,
        expires INTEGER NOT NULL, budget INTEGER NOT NULL, used INTEGER DEFAULT 0, revoked INTEGER DEFAULT 0);
    CREATE TABLE entities (id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL, aliases TEXT NOT NULL,
        attrs TEXT NOT NULL, scope TEXT NOT NULL, created INTEGER NOT NULL);
    CREATE TABLE edges (id TEXT PRIMARY KEY, src TEXT NOT NULL, rel TEXT NOT NULL, dst TEXT, value TEXT,
        valid_at REAL, invalid_at REAL, created_at REAL NOT NULL, expired_at REAL, source TEXT NOT NULL,
        confidence REAL NOT NULL, scope TEXT NOT NULL, owner TEXT, memory TEXT NOT NULL, retention REAL);
    CREATE INDEX edges_src ON edges(src, rel); CREATE INDEX edges_dst ON edges(dst);
    CREATE TABLE runs (id TEXT PRIMARY KEY, intent TEXT NOT NULL, kind TEXT NOT NULL, created_by TEXT NOT NULL,
        state TEXT NOT NULL, slots TEXT NOT NULL, lang TEXT, channel TEXT, scope TEXT NOT NULL,
        trace_id TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, outcome TEXT);
    CREATE TABLE steps (run_id TEXT NOT NULL, id TEXT NOT NULL, agent TEXT NOT NULL, skill TEXT NOT NULL,
        args TEXT NOT NULL, deps TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER DEFAULT 0,
        max_attempts INTEGER DEFAULT 3, not_before REAL DEFAULT 0, result TEXT, error TEXT,
        needs_approval INTEGER DEFAULT 0, started REAL, ended REAL, PRIMARY KEY (run_id, id));
    CREATE TABLE approvals (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, step_id TEXT NOT NULL, role TEXT NOT NULL,
        summary TEXT NOT NULL, state TEXT NOT NULL, decided_by TEXT, reason TEXT, created REAL NOT NULL, decided REAL);
    CREATE TABLE comments (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, step_id TEXT, author TEXT NOT NULL,
        text TEXT NOT NULL, t REAL NOT NULL);
    CREATE TABLE spans (span_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, parent TEXT, name TEXT NOT NULL,
        start_ns INTEGER NOT NULL, end_ns INTEGER, attrs TEXT NOT NULL, status TEXT);
    CREATE INDEX spans_trace ON spans(trace_id);
    CREATE TABLE dlq (id INTEGER PRIMARY KEY, run_id TEXT, step_id TEXT, error TEXT, t REAL);
    CREATE TABLE evals (id INTEGER PRIMARY KEY, suite TEXT, case_id TEXT, variant TEXT, ok INTEGER,
        score REAL, detail TEXT, t REAL);
    CREATE TABLE capabilities (name TEXT NOT NULL, scope TEXT NOT NULL, enabled INTEGER NOT NULL,
        percent INTEGER DEFAULT 100, updated REAL, by TEXT, PRIMARY KEY (name, scope));
    """,
    # 2: datasets acquired from targets (lineage + quality)
    """
    CREATE TABLE datasets (id TEXT PRIMARY KEY, device TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
        retrieved REAL NOT NULL, events INTEGER, quality REAL, issues TEXT, ledger_head TEXT, stored TEXT);
    """,
    # 3: concurrency and security hardening
    #    leases: one run at a time may change a device (target-session lease)
    #    rate: per-principal, per-minute counters shared by every process on this store
    #    stream_tickets: single-use, short-lived tickets for the event stream (no tokens in URLs)
    #    anchors: target ledger heads recorded by the host (independent anchoring of twigd's log)
    """
    CREATE TABLE leases (device TEXT PRIMARY KEY, run_id TEXT NOT NULL, acquired REAL NOT NULL, expires REAL NOT NULL);
    CREATE TABLE rate (principal TEXT NOT NULL, minute INTEGER NOT NULL, n INTEGER NOT NULL,
        PRIMARY KEY (principal, minute));
    CREATE TABLE stream_tickets (hash TEXT PRIMARY KEY, principal TEXT NOT NULL, expires REAL NOT NULL);
    CREATE TABLE anchors (id INTEGER PRIMARY KEY, device TEXT NOT NULL, seq INTEGER NOT NULL, head TEXT NOT NULL,
        t REAL NOT NULL, journal_seq INTEGER);
    """,
    # 4: TWIG Exchange (experiment capsules, their chain index for equivocation checks,
    #    and pending assistant actions awaiting the person's confirmation)
    """
    CREATE TABLE capsules (id TEXT PRIMARY KEY, digest TEXT NOT NULL, origin TEXT NOT NULL, state TEXT NOT NULL,
        title TEXT NOT NULL, app TEXT, flag TEXT, control TEXT, treatment TEXT, verdict TEXT, source TEXT NOT NULL,
        platform TEXT, publisher TEXT, body TEXT NOT NULL, assessment TEXT NOT NULL, sources TEXT NOT NULL,
        owner TEXT NOT NULL, scope TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
        reproduction TEXT, published TEXT, history TEXT NOT NULL);
    CREATE INDEX capsules_flag ON capsules(flag, control, treatment);
    CREATE TABLE capsule_chain (root TEXT NOT NULL, pos INTEGER NOT NULL, h TEXT NOT NULL, capsule TEXT NOT NULL,
        PRIMARY KEY (root, pos, capsule));
    CREATE TABLE exchange_pending (id TEXT PRIMARY KEY, principal TEXT NOT NULL, action TEXT NOT NULL,
        args TEXT NOT NULL, summary TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL);
    """,
]


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("TWIG_DB") or os.path.join(HOME, "twig.db")
        if self.path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    def migrate(self) -> int:
        with self.lock:
            have = self.db.execute("SELECT name FROM sqlite_master WHERE name='meta'").fetchone()
            row = have and self.db.execute("SELECT v FROM meta WHERE k='schema_version'").fetchone()
            v = int(row[0]) if row else 0
            for i, sql in enumerate(MIGRATIONS[v:], v + 1):
                self.db.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in [s for s in sql.split(";") if s.strip()]:
                        self.db.execute(stmt)
                    self.db.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(i),))
                    self.db.execute("COMMIT")
                except Exception:
                    self.db.execute("ROLLBACK")
                    raise
            return len(MIGRATIONS)

    @contextlib.contextmanager
    def tx(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        r = self.q(sql, args)
        return r[0] if r else None

    def x(self, sql: str, args=()) -> int:
        with self.lock:
            return self.db.execute(sql, args).rowcount

    def meta(self, k: str, v: str | None = None) -> str | None:
        if v is not None:
            self.x("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, v))
            return v
        r = self.one("SELECT v FROM meta WHERE k=?", (k,))
        return r["v"] if r else None

    def close(self) -> None:
        """Close the connection (idempotent). Long-lived processes keep it open."""
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None

    def backup(self, dest: str) -> str:
        with self.lock:
            out = sqlite3.connect(dest)
            self.db.backup(out)
            out.close()
        return dest


def dumps(o) -> str:
    return json.dumps(o, separators=(",", ":"), ensure_ascii=False, default=str)


def now() -> float:
    return time.time()
