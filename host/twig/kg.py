"""Temporal knowledge graph (bi-temporal edges, as in Graphiti/Zep):

- valid_at / invalid_at: when the fact was true in the world;
- created_at / expired_at: when the system believed it.

Facts are never overwritten. A new value for a single-valued relation
invalidates the old edge; a correction expires it; `forget` deletes it and
leaves only a journal record that something was forgotten. Every edge carries
source, confidence, scope (tenancy), owner, memory kind
(semantic | episodic | procedural | temporal) and an optional retention.

Entity resolution: one canonical id per (type, normalised name), plus
aliases ("car-17", "CAR17", "root@10.0.0.17" can be the same device).
GraphRAG: `context()` walks the scoped, currently-valid neighbourhood of the
entities a question mentions and returns cited facts for the prompt."""
from __future__ import annotations

import json
import re
import secrets
import time

from .journal import Journal
from .store import Store, dumps

FUNCTIONAL = {"value", "verdict", "pwcet_1e9_ns", "state", "decision", "quality", "default", "owner", "budget_ns",
              "status", "success_rate", "head"}
MEMORY_KINDS = {"semantic", "episodic", "procedural", "temporal"}


def functional(rel: str) -> bool:
    return rel in FUNCTIONAL or rel.startswith("value:")


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


class KG:
    def __init__(self, store: Store, journal: Journal):
        self.s, self.j = store, journal

    # ------------------------------------------------------------ entities --
    def resolve(self, name: str, type_: str | None = None) -> dict | None:
        n = norm(name)
        rows = self.s.q("SELECT * FROM entities" + (" WHERE type=?" if type_ else ""), (type_,) if type_ else ())
        for r in rows:
            if n == norm(r["name"]) or n in json.loads(r["aliases"]) or n == norm(r["id"]):
                return r
        return None

    def entity(self, type_: str, name: str, attrs: dict | None = None, scope: str = "org",
               aliases: list[str] | None = None) -> str:
        e = self.resolve(name, type_)
        if e:
            if aliases:
                self.alias(e["id"], *aliases)
            return e["id"]
        eid = f"{type_}:{name}"
        self.s.x("INSERT OR IGNORE INTO entities VALUES (?,?,?,?,?,?,?)",
                 (eid, type_, str(name), dumps(sorted({norm(a) for a in aliases or []})), dumps(attrs or {}), scope,
                  int(time.time())))
        return eid

    def alias(self, eid: str, *names: str) -> None:
        r = self.s.one("SELECT aliases FROM entities WHERE id=?", (eid,))
        if r:
            al = set(json.loads(r["aliases"])) | {norm(n) for n in names}
            self.s.x("UPDATE entities SET aliases=? WHERE id=?", (dumps(sorted(al)), eid))

    def merge(self, keep: str, drop: str, actor: str = "system") -> int:
        """Entity resolution after the fact: repoint edges, keep aliases."""
        d = self.s.one("SELECT * FROM entities WHERE id=?", (drop,))
        if not d:
            return 0
        self.alias(keep, d["name"], *json.loads(d["aliases"]))
        n = self.s.x("UPDATE edges SET src=? WHERE src=?", (keep, drop)) + \
            self.s.x("UPDATE edges SET dst=? WHERE dst=?", (keep, drop))
        self.s.x("DELETE FROM entities WHERE id=?", (drop,))
        self.j.append("entity_merged", actor=actor, subject=keep, merged=drop, edges=n)
        return n

    # --------------------------------------------------------------- facts --
    def assert_(self, src: str, rel: str, dst: str | None = None, value=None, *, source: str,
                valid_at: float | None = None, confidence: float = 1.0, scope: str = "org", owner: str | None = None,
                memory: str = "semantic", retention_s: float | None = None, actor: str = "system") -> dict:
        assert memory in MEMORY_KINDS, memory
        t = time.time()
        va = valid_at if valid_at is not None else t
        val = dumps(value) if value is not None else None
        out = {"id": None, "invalidated": [], "conflict": None}
        cur = self.current(src, rel, scope=None) if functional(rel) else \
            [e for e in self.current(src, rel, scope=None) if e["dst"] == dst and e["value"] == val]
        for old in cur:
            if old["dst"] == dst and old["value"] == val:
                if old["scope"] == scope:          # same fact again: reinforce, do not duplicate
                    newc = min(1.0, max(old["confidence"], confidence))
                    self.s.x("UPDATE edges SET confidence=? WHERE id=?", (newc, old["id"]))
                    out["id"] = old["id"]
                    return out
                continue
            if not functional(rel) or old["scope"] != scope:
                continue
            if va >= (old["valid_at"] or 0):
                self.s.x("UPDATE edges SET invalid_at=? WHERE id=?", (va, old["id"]))
                out["invalidated"].append(old["id"])
                if abs(va - (old["valid_at"] or 0)) < 1.0 and old["source"] != source:
                    out["conflict"] = {"with": old["id"], "old_source": old["source"], "new_source": source}
            else:                                   # late-arriving older fact: store it as history
                va_end = old["valid_at"]
                for h in self.s.q("SELECT id FROM edges WHERE src=? AND rel=? AND scope=? AND valid_at <= ? AND "
                                  "invalid_at > ? AND expired_at IS NULL", (src, rel, scope, va, va)):
                    self.s.x("UPDATE edges SET invalid_at=? WHERE id=?", (va, h["id"]))
                    out["invalidated"].append(h["id"])
                eid = self._insert(src, rel, dst, val, va, va_end, t, source, confidence, scope, owner, memory,
                                   retention_s)
                out["id"] = eid
                return out
        out["id"] = self._insert(src, rel, dst, val, va, None, t, source, confidence, scope, owner, memory, retention_s)
        if out["invalidated"]:
            self.j.append("fact_invalidated", actor=actor, subject=src, rel=rel, by=out["id"], old=out["invalidated"])
        if out["conflict"]:
            self.j.append("fact_conflict", actor=actor, subject=src, rel=rel, **out["conflict"])
        return out

    def _insert(self, src, rel, dst, val, va, ia, t, source, conf, scope, owner, memory, retention_s) -> str:
        eid = secrets.token_hex(8)
        self.s.x("INSERT INTO edges VALUES (?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?)",
                 (eid, src, rel, dst, val, va, ia, t, source, conf, scope, owner, memory,
                  t + retention_s if retention_s else None))
        return eid

    def correct(self, edge_id: str, *, dst=None, value=None, source: str, actor: str) -> dict:
        old = self.s.one("SELECT * FROM edges WHERE id=?", (edge_id,))
        if not old:
            raise KeyError(edge_id)
        self.s.x("UPDATE edges SET expired_at=? WHERE id=?", (time.time(), edge_id))
        new = self._insert(old["src"], old["rel"], dst if dst is not None else old["dst"],
                           dumps(value) if value is not None else old["value"], old["valid_at"], old["invalid_at"],
                           time.time(), source, 1.0, old["scope"], old["owner"], old["memory"], None)
        self.j.append("fact_corrected", actor=actor, subject=old["src"], rel=old["rel"], old=edge_id, new=new)
        return {"id": new, "expired": edge_id}

    def forget(self, *, edge: str | None = None, entity: str | None = None, scope: str | None = None,
               actor: str = "system") -> int:
        if not (edge or entity or scope):
            raise ValueError("forget needs an edge, entity or scope")
        cond, args = [], []
        if edge:
            cond.append("id=?"); args.append(edge)          # noqa: E702
        if entity:
            cond.append("(src=? OR dst=?)"); args += [entity, entity]  # noqa: E702
        if scope:
            cond.append("scope=?"); args.append(scope)      # noqa: E702
        n = self.s.x("DELETE FROM edges WHERE " + " AND ".join(cond), args)
        if entity:
            self.s.x("DELETE FROM entities WHERE id=?", (entity,))
        self.j.append("forgotten", actor=actor, edges=n, entity=entity, scope=scope, edge=edge)
        return n

    def gc(self) -> int:
        n = self.s.x("DELETE FROM edges WHERE retention IS NOT NULL AND retention < ?", (time.time(),))
        if n:
            self.j.append("retention_gc", edges=n)
        return n

    # --------------------------------------------------------------- query --
    def current(self, src: str | None = None, rel: str | None = None, *, at: float | None = None,
                known_at: float | None = None, scope: list[str] | str | None = None) -> list[dict]:
        at = at if at is not None else time.time()
        kt = known_at if known_at is not None else time.time()
        sql = ("SELECT * FROM edges WHERE (valid_at IS NULL OR valid_at <= ?) AND (invalid_at IS NULL OR invalid_at > ?)"
               " AND created_at <= ? AND (expired_at IS NULL OR expired_at > ?)")
        args: list = [at, at, kt, kt]
        if src:
            sql += " AND src=?"; args.append(src)  # noqa: E702
        if rel:
            sql += " AND rel=?"; args.append(rel)  # noqa: E702
        if scope:
            sc = [scope] if isinstance(scope, str) else scope
            sql += f" AND scope IN ({','.join('?' * len(sc))})"; args += sc  # noqa: E702
        return self.s.q(sql + " ORDER BY valid_at", args)

    def history(self, src: str, rel: str) -> list[dict]:
        return self.s.q("SELECT * FROM edges WHERE src=? AND rel=? ORDER BY valid_at, created_at", (src, rel))

    def neighbourhood(self, eid: str, depth: int = 2, scope=None, limit: int = 60) -> list[dict]:
        seen, frontier, out = {eid}, [eid], []
        for _ in range(depth):
            nxt = []
            for e in frontier:
                rows = self.current(e, scope=scope) + [r for r in self.s.q(
                    "SELECT * FROM edges WHERE dst=? AND invalid_at IS NULL AND expired_at IS NULL", (e,))
                    if not scope or r["scope"] in ([scope] if isinstance(scope, str) else scope)]
                for r in rows:
                    if r["id"] in {o["id"] for o in out}:
                        continue
                    out.append(r)
                    for n in (r["src"], r["dst"]):
                        if n and n not in seen:
                            seen.add(n)
                            nxt.append(n)
                    if len(out) >= limit:
                        return out
            frontier = nxt
        return out

    def mentioned(self, text: str) -> list[str]:
        words = {norm(w) for w in re.findall(r"[A-Za-z0-9._@-]+", text)} - {""}
        hits = []
        for r in self.s.q("SELECT id, name, aliases FROM entities"):
            names = {norm(r["name"])} | set(json.loads(r["aliases"]))
            if names & words:
                hits.append(r["id"])
        return hits

    def context(self, text: str, scope=None, depth: int = 2, limit: int = 40) -> tuple[str, list[dict]]:
        """GraphRAG context: cited, currently-valid facts around mentioned entities."""
        facts: dict[str, dict] = {}
        for e in self.mentioned(text):
            for r in self.neighbourhood(e, depth, scope, limit):
                facts[r["id"]] = r
        lineage = {"derived_from", "head", "retrieved_by", "quality"}
        rank = {"semantic": 0, "temporal": 0, "procedural": 1, "episodic": 2}
        rows = sorted(facts.values(), key=lambda r: (r["rel"] in lineage, rank[r["memory"]], -(r["valid_at"] or 0),
                                                     -r["confidence"]))[:limit]
        lines = [f"[F:{r['id']}] {r['src']} {r['rel']} {r['dst'] if r['dst'] else json.loads(r['value'] or 'null')}"
                 f" (since {time.strftime('%Y-%m-%d %H:%M', time.gmtime(r['valid_at'] or 0))}Z, source {r['source']}, "
                 f"confidence {r['confidence']:.2f})" for r in rows]
        return "\n".join(lines), rows

    def graph(self, eid: str | None = None, depth: int = 2, scope=None, limit: int = 150) -> dict:
        rows = self.neighbourhood(eid, depth, scope, limit) if eid else self.current(scope=scope)[-limit:]
        ids = {eid} if eid else set()
        for r in rows:
            ids |= {r["src"]} | ({r["dst"]} if r["dst"] else set())
        ents = {e["id"]: e for e in self.s.q("SELECT id, type, name FROM entities")}
        return {"nodes": [{"id": i, "type": ents.get(i, {}).get("type", i.split(":")[0]),
                           "label": ents.get(i, {}).get("name", i)} for i in sorted(ids)],
                "edges": [{"id": r["id"], "from": r["src"], "rel": r["rel"], "to": r["dst"],
                           "value": json.loads(r["value"]) if r["value"] else None, "source": r["source"],
                           "confidence": r["confidence"], "memory": r["memory"], "valid_at": r["valid_at"]}
                          for r in rows]}
