"""TWIG Exchange: share, import, compare and reproduce experiment capsules.

Engineering knowledge travels; safety authority stays local.

- Local experiments (stored datasets, or any twigd events.jsonl given on the CLI)
  become capsules (capsule.py) after a preview of exactly what is shared.
- Received capsules are validated (digest, chain slice, re-derivation,
  platform consistency, equivocation) and stored with a trust state that
  belongs to this installation only:

      IMPORTED -> INSPECTED -> COMPATIBILITY_CHECKED -> REPRODUCED -> LOCALLY_VALIDATED
                                                                  \\-> REPRODUCTION_DISAGREES

- An imported result never becomes local evidence. It is not written to fleet
  memory (memory.json), so it cannot satisfy a rollout's evidence gate, and its
  knowledge-graph facts are episodic, low-confidence and sourced "capsule:<id>".
- Reproducing means a new `reproduce` workflow run. The `target.start` step waits for a
  human approval and twigd's admission control and guardrail still decide on the
  target. The local result is attested against the capsule and becomes a new
  capsule of its own that cites the original.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from . import capsule as C
from .store import dumps

LIFECYCLE = ["IMPORTED", "INSPECTED", "COMPATIBILITY_CHECKED", "REPRODUCED", "LOCALLY_VALIDATED"]
TERMINAL_OTHER = ["REPRODUCTION_DISAGREES"]
LOCAL_STATE = "LOCAL_EVIDENCE"
CONFIDENCE = {"local": 1.0, "match": 0.5, "not_possible": 0.2}


class ExchangeError(ValueError):
    def __init__(self, reasons):
        self.reasons = [reasons] if isinstance(reasons, str) else list(reasons)
        super().__init__("; ".join(self.reasons))


class Exchange:
    def __init__(self, sys):
        self.sys = sys
        self.s, self.j, self.kg = sys.store, sys.journal, sys.kg

    # ------------------------------------------------------------ helpers --
    def _row(self, cid: str) -> dict:
        r = self.s.one("SELECT * FROM capsules WHERE id=?", (cid,))
        if not r:
            raise KeyError(cid)
        for k in ("body", "assessment", "sources", "reproduction", "published", "history"):
            r[k] = json.loads(r[k]) if r[k] else None
        return r

    def resolve(self, ref: str, user: dict | None = None) -> dict:
        """A capsule id, a unique id prefix, or 'latest'."""
        ref = (ref or "").strip()
        rows = self.visible(user)
        if ref in ("latest", "last", ""):
            if not rows:
                raise KeyError("no capsules yet")
            return self._row(rows[0]["id"])
        hits = [r for r in rows if r["id"] == ref or r["id"].startswith(ref) or r["id"][4:].startswith(ref)]
        if len(hits) != 1:
            raise KeyError(f"{ref!r} matches {len(hits)} capsules")
        return self._row(hits[0]["id"])

    def visible(self, user: dict | None) -> list[dict]:
        rows = self.s.q("SELECT id, scope FROM capsules ORDER BY updated DESC")
        return [r for r in rows if not user or r["scope"] in user.get("scopes", ["org"])]

    def _state(self, cid: str, new: str, actor: str, why: str, **extra) -> None:
        r = self._row(cid)
        hist = r["history"] or []
        hist.append({"t": time.time(), "state": new, "by": actor, "why": why})
        self.s.x("UPDATE capsules SET state=?, history=?, updated=? WHERE id=?", (new, dumps(hist), time.time(), cid))
        self.j.append("capsule_state", actor=actor, subject=cid, state=new, why=why, **extra)
        ent = self.kg.entity("capsule", cid)
        self.kg.assert_(ent, "status", value=new, source=f"local:{actor}", memory="temporal", actor=actor)

    def _advance(self, cid: str, to: str, actor: str, why: str) -> None:
        """Move forward along the lifecycle only (never backwards, never skip trust)."""
        r = self._row(cid)
        if r["origin"] != "imported" or r["state"] in TERMINAL_OTHER:
            return
        cur = LIFECYCLE.index(r["state"]) if r["state"] in LIFECYCLE else 0
        if LIFECYCLE.index(to) > cur:
            self._state(cid, to, actor, why)

    # ------------------------------------------------------ local sources --
    def experiments(self) -> list[dict]:
        """Completed experiments in this installation's stored datasets: what can be shared."""
        import twig_analyze as ta
        out = []
        for d in self.s.q("SELECT id, device, stored, retrieved FROM datasets ORDER BY retrieved DESC LIMIT 50"):
            if not d["stored"] or not os.path.exists(d["stored"]):
                continue
            try:
                summ = ta.summarise(d["stored"])
            except (SystemExit, Exception):  # noqa: BLE001 - an unreadable dataset is skipped, not fatal
                continue
            for x in summ["experiments"]:
                out.append({"dataset": d["id"], "device": d["device"], "exp": x["id"], "flag": x["key"],
                            "control": x["control_name"], "treatment": x["treatment_name"], "verdict": x["verdict"],
                            "pairs": x.get("pairs"), "retrieved": d["retrieved"]})
        return out

    def _dataset_path(self, dataset: str) -> str:
        return self.sys.datasets.path(dataset)

    # ------------------------------------------------------------- create --
    def preview(self, *, dataset: str | None = None, path: str | None = None, exp: str, **opts) -> dict:
        src = self._dataset_path(dataset) if dataset else path
        if not src:
            raise ExchangeError("choose a stored dataset (or, from the CLI, an events.jsonl)")
        r = C.build(src, exp, **opts)
        return {"preview": r["preview"], "capsule": r["capsule"]}

    def create(self, *, user: dict | None, dataset: str | None = None, path: str | None = None, exp: str,
               reproduction_of: str | None = None, **opts) -> dict:
        src = self._dataset_path(dataset) if dataset else path
        if not src:
            raise ExchangeError("choose a stored dataset (or, from the CLI, an events.jsonl)")
        if reproduction_of:
            opts.setdefault("declared", {})["reproduction_of"] = reproduction_of
        r = C.build(src, exp, **opts)
        c = r["capsule"]
        a = C.validate(json.loads(json.dumps(c)))       # the same checks a recipient will run
        actor = (user or {}).get("id", "cli")
        existed = self.s.one("SELECT id FROM capsules WHERE id=?", (c["capsule_id"],))
        if not existed:
            self._store(c, a, origin="local", state=LOCAL_STATE, actor=actor, scope="org",
                        source={"kind": "local", "dataset": dataset, "file": os.path.basename(src) if src else None})
            self.j.append("capsule_created", actor=actor, subject=c["capsule_id"], exp=exp, source=c["execution_status"]["source"],
                          disclosed=c["redaction"]["disclosed_lines"], reproduction_of=reproduction_of)
        return {"capsule_id": c["capsule_id"], "preview": r["preview"], "existed": bool(existed)}

    def _store(self, c: dict, a: dict, *, origin: str, state: str, actor: str, scope: str, source: dict) -> None:
        ex = c["experiment"]
        t = time.time()
        a = {k: v for k, v in a.items() if k != "index"}
        with self.s.tx() as db:
            db.execute("INSERT INTO capsules VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,?)",
                       (c["capsule_id"], c["integrity"]["digest"], origin, state, c["title"],
                        c["workload"].get("application"), ex["flag"], str(ex["control"]), str(ex["treatment"]),
                        c["statistical_result"]["verdict"], a.get("source") or c["execution_status"]["source"],
                        c["source"].get("platform"), c["publisher"]["pseudonym"], dumps(c), dumps(a), dumps([source]),
                        actor, scope, t, t, dumps([{"t": t, "state": state, "by": actor, "why": origin}])))
        self._index_chain(c)
        self._graph(c, origin, a)

    def _index_chain(self, c: dict) -> None:
        ch = (c.get("evidence") or {}).get("chain")
        if not ch:
            return
        root, pos = None, 0
        rows = []
        for e in ch["entries"]:
            if "line" in e:
                h = e["line"][-66:-2]
                root = root or h
                rows.append((root, pos, h, c["capsule_id"]))
                pos += 1
            else:
                pos += e["elided"]
                rows.append((root, pos - 1, e["h"], c["capsule_id"]))
        with self.s.tx() as db:
            db.executemany("INSERT OR IGNORE INTO capsule_chain VALUES (?,?,?,?)", rows)

    def conflicts(self, c: dict, a: dict) -> list[str]:
        """Equivocation: another stored capsule from the same ledger (same root)
        records a different hash at the same position."""
        ch = (c.get("evidence") or {}).get("chain")
        if not ch or not a.get("root_h"):
            return []
        out = []
        known = {(r["pos"]): (r["h"], r["capsule"]) for r in
                 self.s.q("SELECT pos, h, capsule FROM capsule_chain WHERE root=? AND capsule<>?",
                          (a["root_h"], c["capsule_id"]))}
        pos = 0
        for e in ch["entries"]:
            if "line" in e:
                h, p = e["line"][-66:-2], pos
                pos += 1
            else:
                pos += e["elided"]
                h, p = e["h"], pos - 1
            if p in known and known[p][0] != h:
                out.append(f"capsule {known[p][1]} from the same ledger records a different event at seq {p}: "
                           "the two histories conflict (equivocation)")
                if len(out) >= 3:
                    break
        return out

    def _graph(self, c: dict, origin: str, a: dict) -> None:
        """Knowledge-graph facts, all sourced to the capsule. Imported facts are
        episodic and low-confidence; they never become 'variant' entities, so they
        cannot add names to the local flag catalogue the planner uses."""
        kg, cid, ex = self.kg, c["capsule_id"], c["experiment"]
        src = f"capsule:{cid}"
        conf = CONFIDENCE["local"] if origin == "local" else CONFIDENCE.get(a.get("rederived"), 0.2)
        cap = kg.entity("capsule", cid, attrs={"title": c["title"], "origin": origin})
        F = lambda rel, dst=None, value=None: kg.assert_(cap, rel, dst, value, source=src, confidence=conf,  # noqa: E731
                                                         memory="episodic", actor="exchange")
        if c["workload"].get("application"):
            F("about_app", kg.entity("app", c["workload"]["application"]))
        F("tests_flag", kg.entity("flag", ex["flag"]))
        F("control", kg.entity("capsule_variant", f"{ex['flag']}={ex['control']}"))
        F("treatment", kg.entity("capsule_variant", f"{ex['flag']}={ex['treatment']}"))
        prof = f"{c['execution_status']['source']}/{c['source'].get('twigd_version') or '?'}/" \
               f"{(c['source'].get('declared') or {}).get('architecture') or '?'}"
        F("measured_on", kg.entity("target_profile", prof))
        F("published_by", kg.entity("publisher", c["publisher"]["pseudonym"]))
        F("reported_verdict", value=c["statistical_result"]["verdict"])
        F("evidence_level", value={"chain": a.get("chain"), "rederived": a.get("rederived"), "origin": origin})
        repro = (c["source"].get("declared") or {}).get("reproduction_of")
        if repro and C.ID_RE.match(str(repro)):
            F("reproduces", kg.entity("capsule", repro))

    # ------------------------------------------------------------- import --
    def import_text(self, data: bytes | str, *, user: dict | None, source: dict | None = None) -> dict:
        actor = (user or {}).get("id", "cli")
        try:
            c = C.parse(data)
            a = C.validate(c)
            bad = self.conflicts(c, a)
            if bad:
                raise C.CapsuleError(bad)
        except C.CapsuleError as e:
            self.j.append("capsule_import_refused", actor=actor, reasons=e.reasons[:5],
                          source=(source or {}).get("kind", "file"))
            raise ExchangeError(e.reasons) from None
        cid = c["capsule_id"]
        src = dict(source or {"kind": "file"})
        src["t"] = time.time()
        have = self.s.one("SELECT id, origin, sources FROM capsules WHERE id=?", (cid,))
        if have:
            srcs = json.loads(have["sources"])
            srcs.append(src)
            self.s.x("UPDATE capsules SET sources=?, updated=? WHERE id=?", (dumps(srcs[-20:]), time.time(), cid))
            self.j.append("capsule_import_duplicate", actor=actor, subject=cid, origin=have["origin"])
            return {"capsule_id": cid, "duplicate": True, "origin": have["origin"], "assessment": self._row(cid)["assessment"]}
        self._store(c, a, origin="imported", state="IMPORTED", actor=actor, scope="org", source=src)
        self.j.append("capsule_imported", actor=actor, subject=cid, source=a["source"], chain=a["chain"],
                      rederived=a["rederived"], transport=src.get("kind"), attested_owner=src.get("owner"))
        return {"capsule_id": cid, "duplicate": False, "assessment": {k: v for k, v in a.items() if k != "index"},
                "state": "IMPORTED"}

    def import_url(self, url: str, *, user: dict | None, provider=None) -> dict:
        """Fetch a capsule from a gist link (read-only; allow-listed hosts only) and import it."""
        from .share import GistProvider
        body, att = (provider or GistProvider()).fetch(url)
        return self.import_text(body, user=user, source=att)

    def publish(self, cid: str, visibility: str, *, user: dict | None, provider=None, confirmed: bool = False) -> dict:
        """Publish a capsule through a configured provider. Needs an explicit
        visibility and an explicit confirmation; the result is recorded only
        after the provider confirmed it and the read-back matched."""
        from .share import GistProvider, ShareError
        if not confirmed:
            raise ExchangeError("publishing needs an explicit confirmation")
        r = self._row(cid)
        actor = (user or {}).get("id", "cli")
        try:
            res = (provider or GistProvider()).publish(C.dumps_pretty(r["body"]), cid, visibility, r["title"])
        except ShareError as e:
            self.j.append("capsule_publish_failed", actor=actor, subject=cid, error_kind=e.kind, error=str(e)[:200])
            raise
        pubs = r["published"] or []
        pubs.append({**res, "t": time.time(), "by": actor})
        self.s.x("UPDATE capsules SET published=?, updated=? WHERE id=?", (dumps(pubs), time.time(), cid))
        self.j.append("capsule_published", actor=actor, subject=cid, provider=res["provider"], visibility=visibility,
                      url=res["url"])
        return res

    def export(self, cid: str, user: dict | None = None) -> str:
        r = self._row(cid)
        self.j.append("capsule_exported", actor=(user or {}).get("id", "cli"), subject=cid)
        return C.dumps_pretty(r["body"])

    # ------------------------------------------------------------- views ---
    def card(self, r: dict) -> dict:
        b, a = r["body"], r["assessment"]
        m = (b["statistical_result"].get("metric") or {})
        return {"id": r["id"], "title": r["title"], "origin": r["origin"], "state": r["state"], "app": r["app"],
                "flag": r["flag"], "control": r["control"], "treatment": r["treatment"], "verdict": r["verdict"],
                "source": r["source"], "source_text": C.SOURCE_TEXT.get(r["source"], r["source"]),
                "simulated": r["source"] != "qnx_target", "publisher": r["publisher"],
                "pairs": b["statistical_result"].get("pairs"), "delta_pct": m.get("delta_pct"), "p": m.get("p"),
                "chain": a.get("chain"), "rederived": a.get("rederived"), "created": r["created"],
                "updated": r["updated"], "attested_owner": next((s.get("owner") for s in r["sources"] or [] if s.get("owner")), None),
                "reproduction": r["reproduction"], "published": r["published"],
                "budget_us": b["workload"].get("budget_us"), "period_us": b["workload"].get("period_us"),
                "location": (lambda L: {k: L[k] for k in ("label", "lat", "lon")} if L else None)(
                    b["publisher"].get("location"))}

    def detail(self, cid: str, user: dict | None = None) -> dict:
        r = self._row(cid)
        if user and r["scope"] not in user.get("scopes", ["org"]):
            raise PermissionError("not in your scopes")
        return {"card": self.card(r), "capsule": r["body"], "assessment": r["assessment"], "history": r["history"],
                "sources": r["sources"], "trust": self.trust(r), "related": self.related(cid, user)}

    def trust(self, r: dict) -> list[dict]:
        """The separate questions a recipient should ask, each answered separately."""
        a, b = r["assessment"], r["body"]
        rep = r["reproduction"] or {}
        att = next((s for s in r["sources"] or [] if s.get("owner")), None)
        local = r["origin"] == "local"
        return [
            {"q": "Publisher-reported result", "a": f"{b['statistical_result']['verdict']} (from {r['publisher']})",
             "level": "info"},
            {"q": "File integrity (SHA-256 digest)", "a": "matches: the file is unchanged since it was sealed" if
             a.get("integrity") == "ok" else "not checked", "level": "ok" if a.get("integrity") == "ok" else "warn"},
            {"q": "Ledger evidence (hash-chain slice)", "a": {
                "verified": f"{a.get('disclosed')} of {a.get('length')} ledger events disclosed; chain verified to its head",
                "not_included": "no evidence disclosed: report only"}.get(a.get("chain"), str(a.get("chain"))),
             "level": "ok" if a.get("chain") == "verified" else "warn"},
            {"q": "Numbers recomputed from the evidence", "a": {"match": "the verdict and statistics recompute exactly",
                                                               "not_possible": "cannot be recomputed"}.get(a.get("rederived"), "?"),
             "level": "ok" if a.get("rederived") == "match" else "warn"},
            {"q": "Where it ran (from the ledger, not the publisher)", "a": C.SOURCE_TEXT.get(r["source"], r["source"]),
             "level": "ok" if r["source"] == "qnx_target" else "warn"},
            {"q": "Who published it", "a": (f"GitHub reports the gist owner as {att['owner']} (an account, not a "
                                             "guarantee the measurement is honest)" if att else
                                             "unknown: no transport attested an identity; the pseudonym is self-chosen"),
             "level": "info"},
            {"q": "Where the publisher says they are", "a": (
                f"{b['publisher']['location']['label']}: declared by the publisher at city precision; TWIG cannot "
                "verify it" if b["publisher"].get("location") else "not shared"), "level": "info"},
            {"q": "Authenticity of the measurement", "a": "not provable from a capsule: only a local reproduction "
                                                        "can show it holds on your system", "level": "warn"},
            {"q": "Reproduced on this installation", "a": "this is local evidence" if local else (
                f"yes: run {rep.get('run')}, local verdict {rep.get('local_verdict')} on "
                f"{rep.get('local_source')}" if rep.get("local_verdict") else "no"),
             "level": "ok" if local or rep.get("agree") else "warn"},
            {"q": "Locally validated", "a": "n/a (local)" if local else
             ("yes" if r["state"] == "LOCALLY_VALIDATED" else "no: the local result disagrees" if
              r["state"] == "REPRODUCTION_DISAGREES" else "no"),
             "level": "ok" if r["state"] == "LOCALLY_VALIDATED" or local else "warn"},
        ]

    def search(self, user: dict | None = None, q: str = "", **f) -> list[dict]:
        rows = [self._row(x["id"]) for x in self.visible(user)]
        out = []
        words = [w for w in q.lower().split() if w]
        for r in rows:
            b = r["body"]
            hay = " ".join(str(x) for x in (r["id"], r["title"], r["app"], r["flag"], r["control"], r["treatment"],
                                            r["verdict"], r["source"], r["platform"], r["publisher"], r["state"],
                                            json.dumps(b["source"].get("declared") or {}))).lower()
            if any(w not in hay for w in words):
                continue
            decl = b["source"].get("declared") or {}
            checks = {"app": r["app"], "flag": r["flag"], "control": r["control"], "treatment": r["treatment"],
                      "verdict": r["verdict"], "source": r["source"], "origin": r["origin"], "state": r["state"],
                      "architecture": decl.get("architecture"), "qnx_version": decl.get("qnx_version"),
                      "environment": decl.get("execution_environment")}
            if any(v and str(checks.get(k)) != str(v) for k, v in f.items() if k in checks):
                continue
            out.append(self.card(r))
        return out

    def sections(self, user: dict | None = None) -> dict:
        cards = self.search(user)
        return {
            "counts": {"mine": sum(c["origin"] == "local" for c in cards),
                       "received": sum(c["origin"] == "imported" for c in cards),
                       "needs_reproduction": sum(c["origin"] == "imported" and c["state"] in LIFECYCLE[:3] for c in cards),
                       "validated_locally": sum(c["state"] == "LOCALLY_VALIDATED" for c in cards),
                       "qnx": sum(c["source"] == "qnx_target" for c in cards),
                       "simulated": sum(c["simulated"] for c in cards)},
            "mine": [c for c in cards if c["origin"] == "local"],
            "received": [c for c in cards if c["origin"] == "imported"],
            "shareable": self.experiments(),
        }

    def related(self, cid: str, user: dict | None = None) -> list[dict]:
        r = self._row(cid)
        return [c for c in self.search(user, flag=r["flag"]) if c["id"] != cid and
                {c["control"], c["treatment"]} & {r["control"], r["treatment"]}][:10]

    # -------------------------------------------------------- compare -------
    @staticmethod
    def _dims(a: dict, b: dict) -> list[dict]:
        """Row-by-row comparability of two capsule bodies."""
        da, db = a["source"].get("declared") or {}, b["source"].get("declared") or {}
        wa, wb = a["workload"], b["workload"]
        sa, sb = a["statistical_result"], b["statistical_result"]
        rows = []

        def row(dim, x, y, severity, why_diff):
            same = x == y
            rows.append({"dimension": dim, "a": x, "b": y,
                         "status": "same" if same else ("unknown" if x is None or y is None else severity),
                         "why": "" if same else why_diff})
        row("where it ran (ledger)", a["execution_status"]["source"], b["execution_status"]["source"], "blocking",
            "a simulation and a QNX target do not share timing; latency numbers cannot be compared")
        row("twigd version", a["source"].get("twigd_version"), b["source"].get("twigd_version"), "caution",
            "different supervisors; check the release notes before comparing")
        row("clock (cycles/s)", a["source"].get("cycles_per_sec"), b["source"].get("cycles_per_sec"), "caution",
            "different timebase or CPU")
        row("architecture (declared)", da.get("architecture"), db.get("architecture"), "blocking",
            "different CPU architectures: timing does not transfer")
        row("QNX release (declared)", da.get("qnx_version"), db.get("qnx_version"), "caution", "different OS release")
        row("environment (declared)", da.get("execution_environment"), db.get("execution_environment"), "caution",
            "QEMU, board and simulation differ in timing")
        row("application", wa.get("application"), wb.get("application"), "blocking", "different workloads")
        row("flag", a["experiment"]["flag"], b["experiment"]["flag"], "blocking", "not the same question")
        row("control → treatment", f"{a['experiment']['control']} → {a['experiment']['treatment']}",
            f"{b['experiment']['control']} → {b['experiment']['treatment']}", "blocking", "different variants")
        row("priority", wa.get("priority"), wb.get("priority"), "caution", "different scheduling priority")
        row("period µs", wa.get("period_us"), wb.get("period_us"), "blocking", "different cycle periods")
        row("budget µs", wa.get("budget_us"), wb.get("budget_us"), "caution",
            "different budgets: compare latency as a share of the budget")
        row("guardrail", json.dumps(a.get("guardrail"), sort_keys=True), json.dumps(b.get("guardrail"), sort_keys=True),
            "caution", "different guardrail settings change when a run is cut short")
        pa, pb = sa.get("pairs") or 0, sb.get("pairs") or 0
        rows.append({"dimension": "sample size (pairs)", "a": pa, "b": pb,
                     "status": "same" if pa == pb else "caution" if min(pa, pb) and max(pa, pb) <= 2 * min(pa, pb)
                     else "caution", "why": "" if pa == pb else "different power: an INCONCLUSIVE small run does not "
                     "contradict a decided large one"})
        rows.append({"dimension": "verdict", "a": sa.get("verdict"), "b": sb.get("verdict"),
                     "status": "same" if sa.get("verdict") == sb.get("verdict") else "differs",
                     "why": "" if sa.get("verdict") == sb.get("verdict") else "the experiments reached different conclusions"})
        ra, rb = a["measurements"].get("worst_p99_budget_ratio"), b["measurements"].get("worst_p99_budget_ratio")
        rows.append({"dimension": "worst p99 / budget", "a": ra, "b": rb, "status": "info",
                     "why": "budget-normalised latency (meaningful only when 'where it ran' and 'period' match)"})
        return rows

    def compare(self, a_ref: str, b_ref: str, user: dict | None = None) -> dict:
        a, b = self.resolve(a_ref, user), self.resolve(b_ref, user)
        rows = self._dims(a["body"], b["body"])
        blocking = [r for r in rows if r["status"] == "blocking"]
        caution = [r for r in rows if r["status"] == "caution"]
        same_question = not any(r["dimension"] in ("application", "flag", "control → treatment") for r in blocking)
        overall = ("NOT_COMPARABLE" if not same_question else "TIMING_NOT_COMPARABLE" if blocking
                   else "COMPARABLE_WITH_CAUTION" if caution else "COMPARABLE")
        self.j.append("capsules_compared", actor=(user or {}).get("id", "cli"), subject=a["id"], other=b["id"],
                      overall=overall)
        return {"a": self.card(a), "b": self.card(b), "overall": overall, "rows": rows,
                "explanation": _explain_compare(overall, blocking, caution)}

    # ---------------------------------------------- local compatibility -----
    def local_profile(self, device: str) -> dict:
        """This installation's view of a target: live catalogue and clients
        (read-only twigctl calls) plus the platform from its latest stored ledger."""
        prof = {"device": device, "catalog": None, "clients": None, "platform": None, "classification": None,
                "twigd_version": None, "cycles_per_sec": None, "errors": []}
        try:
            t = self.sys.device(device)
        except KeyError as e:
            prof["errors"].append(str(e).strip("'\""))
            return prof
        for k, fn in (("catalog", t.flags), ("clients", t.clients)):
            try:
                prof[k] = fn()
            except Exception as e:  # noqa: BLE001 - an unreachable target is reported, not fatal
                prof["errors"].append(f"{k}: {type(e).__name__}: {e}")
        d = self.s.one("SELECT stored FROM datasets WHERE device=? ORDER BY retrieved DESC LIMIT 1", (device,))
        if d and d["stored"] and os.path.exists(d["stored"]):
            with open(d["stored"], encoding="utf-8") as f:
                for ln in f:
                    if '"ev":"twigd_start"' in ln or '"ev":"ledger"' in ln:
                        o = json.loads(ln)
                        prof["platform"] = o.get("platform") or prof["platform"]
                        prof["twigd_version"] = o.get("version") or prof["twigd_version"]
                        prof["cycles_per_sec"] = o.get("cycles_per_sec") or prof["cycles_per_sec"]
            prof["classification"] = C.SOURCES.get(prof["platform"]) or (
                "host_test_double" if prof["twigd_version"] == "sim" else "unknown")
        return prof

    def compatibility(self, ref: str, device: str = "default", user: dict | None = None) -> dict:
        r = self.resolve(ref, user)
        b = r["body"]
        prof = self.local_profile(device)
        ex, w = b["experiment"], b["workload"]
        items, missing = [], []

        def it(dim, theirs, mine, status, why=""):
            items.append({"dimension": dim, "capsule": theirs, "local": mine, "status": status, "why": why})
        cat = {f["key"]: f for f in ((prof["catalog"] or {}).get("flags") or [])}
        f = cat.get(ex["flag"])
        if prof["catalog"] is None:
            it("flag catalogue", ex["flag"], None, "unknown", "no reachable local target")
        elif not f:
            it("flag", ex["flag"], None, "blocking", "your application does not declare this flag")
            missing.append(f"flag '{ex['flag']}'")
        else:
            it("flag", ex["flag"], ex["flag"], "same")
            for role in ("control", "treatment"):
                v = ex[role]
                ok = v in (f.get("variants") or []) if f.get("type") == "enum" else _in_range(f, v)
                it(f"{role} value", v, v if ok else None, "same" if ok else "blocking",
                   "" if ok else f"'{v}' is not a valid value of {ex['flag']} here")
                if not ok:
                    missing.append(f"{role} value '{v}'")
        apps = {c["app"]: c for c in ((prof["clients"] or {}).get("clients") or [])}
        a = apps.get(w.get("application"))
        if prof["clients"] is None:
            it("application", w.get("application"), None, "unknown", "no reachable local target")
        elif not a:
            it("application", w.get("application"), None, "blocking", "that application is not registered with "
               "your twigd")
            missing.append(f"application '{w.get('application')}' running under twigd")
        else:
            it("application", w.get("application"), a["app"], "same")
            for dim, key, div in (("period µs", "period_ns", 1000), ("budget µs", "budget_ns", 1000)):
                mine = a.get(key) / div if a.get(key) else None
                th = w.get(dim.split()[0] + "_us")
                it(dim, th, mine, "same" if mine == th else "caution" if mine and th else "unknown",
                   "" if mine == th else "a different period or budget changes what 'meets the deadline' means")
        it("where it ran", b["execution_status"]["source"], prof["classification"],
           "same" if prof["classification"] == b["execution_status"]["source"] else
           "unknown" if not prof["classification"] else "blocking",
           "" if prof["classification"] == b["execution_status"]["source"] else
           "different platforms: timing does not transfer; the result is a hypothesis to test, not proof")
        it("twigd version", b["source"].get("twigd_version"), prof["twigd_version"],
           "same" if prof["twigd_version"] == b["source"].get("twigd_version") else "caution" if prof["twigd_version"]
           else "unknown")
        it("architecture (declared)", (b["source"].get("declared") or {}).get("architecture"), None, "unknown",
           "this installation does not know its target's architecture until a QNX evidence package declares it")
        reproducible = not missing and prof["catalog"] is not None and prof["clients"] is not None
        plan = self.plan(r, prof) if reproducible else None
        out = {"capsule": r["id"], "device": device, "profile_errors": prof["errors"], "items": items,
               "missing": missing, "reproducible": reproducible, "results_transferable": False,
               "why_not_transferable": "a result measured on another system is evidence about that system; on "
                                       "yours it is a hypothesis until a local run reproduces it", "plan": plan}
        if r["origin"] == "imported":
            self._advance(r["id"], "COMPATIBILITY_CHECKED", (user or {}).get("id", "cli"),
                          f"checked against {device}: {'reproducible' if reproducible else 'missing ' + ', '.join(missing)}")
        return out

    def plan(self, r: dict, prof: dict | None = None) -> dict:
        """Reproduction plan: a spec rebuilt from validated capsule fields (never
        copied as text), plus the checklist a person should read first."""
        ex, w = r["body"]["experiment"], r["body"]["workload"]
        sid = "rp" + hashlib.sha256((r["id"] + str(time.time())).encode()).hexdigest()[:8]
        spec = {"key": ex["flag"], "control": str(ex["control"]), "treatment": str(ex["treatment"]), "id": sid,
                "block_ms": int(ex.get("block_ms") or 500), "blocks": int(ex.get("blocks") or 20),
                "washout": int(ex.get("washout_cycles") or 25), "guard": max(1, int(ex.get("guard_misses") or 3)),
                "seed": int(ex.get("seed") or 1)}
        if spec["blocks"] % 2:
            spec["blocks"] += 1
        checklist = [
            f"Run {w.get('application')} under twigd on the target you want to test (period {w.get('period_us')} µs, "
            f"budget {w.get('budget_us')} µs in the original).",
            f"Experiment: {ex['flag']} {ex['control']} → {ex['treatment']}, {spec['blocks']} blocks of {spec['block_ms']} ms, "
            f"washout {spec['washout']}, guard {spec['guard']}, seed {spec['seed']} (the original's randomisation).",
            "The start step waits for an approver; twigd's admission control re-checks the spec on your target.",
            "Your guardrail stays in charge: a treatment that overruns your budget is rolled back and latched here, "
            "whatever the capsule reported.",
            "The local result is recorded as local evidence and compared with the capsule; the capsule's own numbers "
            "never become local evidence.",
        ]
        if r["body"]["execution_status"]["source"] != "qnx_target":
            checklist.insert(0, "The original is a SIMULATION: treat its timing as a rehearsal, not a QNX measurement.")
        return {"spec": spec, "checklist": checklist, "device": (prof or {}).get("device", "default")}

    def mark_inspected(self, ref: str, user: dict | None = None) -> dict:
        r = self.resolve(ref, user)
        self._advance(r["id"], "INSPECTED", (user or {}).get("id", "cli"), "evidence and provenance reviewed")
        return self.card(self._row(r["id"]))

    # ----------------------------------------------------------- reproduce --
    def reproduce(self, ref: str, user: dict, device: str = "default") -> dict:
        """Start a `reproduce` workflow run. Nothing touches the target until a
        human approves the start step; twigd still decides."""
        r = self.resolve(ref, user)
        if r["origin"] != "imported":
            raise ExchangeError("this capsule is already local evidence; start a normal experiment to re-run it")
        run = self.sys.engine.create(f"reproduce capsule {r['id']}", user, None, "exchange", kind="reproduce",
                                     slots={"capsule": r["id"], "devices": [device]})
        self.s.x("UPDATE capsules SET reproduction=?, updated=? WHERE id=?",
                 (dumps({"run": run["id"], "device": device, "state": "requested", "t": time.time()}), time.time(), r["id"]))
        self.j.append("capsule_reproduction_requested", actor=user["id"], subject=r["id"], run=run["id"])
        return {"run": run["id"], "state": run["state"], "capsule": r["id"]}

    def attest(self, cid: str, dataset: str, exp: str, run: str | None = None, device: str = "default") -> dict:
        """Called by the reproduce workflow after the local analysis: record the
        independent local result, package it as a local capsule that cites the
        original, and advance the original's trust state."""
        r = self._row(cid)
        made = self.create(user={"id": "agent:verifier"}, dataset=dataset, exp=exp, reproduction_of=cid,
                           publisher="local-reproduction")
        loc = self._row(made["capsule_id"])
        lv, ov = loc["verdict"], r["verdict"]
        agree = lv == ov
        src = loc["source"]
        rec = {"run": run, "device": device, "dataset": dataset, "exp": exp, "local_capsule": loc["id"],
               "local_verdict": lv, "original_verdict": ov, "agree": agree, "local_source": src, "t": time.time()}
        self.s.x("UPDATE capsules SET reproduction=?, updated=? WHERE id=?", (dumps(rec), time.time(), cid))
        self._advance(cid, "REPRODUCED", "agent:verifier", f"reproduced locally in run {run}")
        if not agree:
            self._state(cid, "REPRODUCTION_DISAGREES", "agent:verifier", f"local verdict {lv} vs reported {ov}")
        elif src in ("qnx_target", "linux_sim"):
            self._advance(cid, "LOCALLY_VALIDATED", "agent:verifier",
                          f"local verdict {lv} agrees (local evidence: {C.SOURCE_TEXT[src]})")
        ent = self.kg.entity("capsule", cid)
        self.kg.assert_(ent, "reproduced_by", self.kg.entity("capsule", loc["id"]), source=f"local:{run}",
                        memory="episodic", actor="agent:verifier")
        self.kg.assert_(ent, "local_verdict", value=lv, source=f"capsule:{loc['id']}", memory="episodic",
                        actor="agent:verifier")
        return rec

    # -------------------------------------------------------------- explain --
    def explain(self, ref: str, user: dict | None = None) -> str:
        r = self.resolve(ref, user)
        b = r["body"]
        sr = b["statistical_result"]
        rb = b["measurements"].get("rollbacks") or []
        parts = [b["summary"]]
        if sr["verdict"] == "REJECT_TREATMENT_GUARDRAIL" and rb:
            x = rb[0]
            lat = (b["measurements"].get("rollback_latency_us") or [None])[0]
            parts.append(f"Why it failed: the treatment missed its deadline ({x.get('window_misses')} miss(es) in a "
                         f"window, mode {x.get('mode')}). twigd rolled {x.get('key')} back to the safe value on the "
                         "target and latched the bad one" + (f"; the loop ran the safe variant {lat:g} µs after the "
                                                              "first miss." if isinstance(lat, (int, float)) else "."))
        if r["origin"] == "imported":
            rep = r["reproduction"] or {}
            if rep.get("local_verdict"):
                parts.append(f"Trust here: {r['state'].replace('_', ' ').lower()}. A local run gave "
                             f"{rep['local_verdict']} ({C.SOURCE_TEXT.get(rep.get('local_source'), '?')}).")
            else:
                parts.append(f"Trust here: {r['state'].replace('_', ' ').lower()}. This is someone else's result: it "
                             "is not local evidence until you reproduce it.")
        return " ".join(parts)


def _in_range(f: dict, v) -> bool:
    try:
        x = int(v)
    except (TypeError, ValueError):
        return False
    if f.get("type") == "bool":
        return x in (0, 1)
    return f.get("min", x) <= x <= f.get("max", x)


def _explain_compare(overall: str, blocking: list, caution: list) -> str:
    if overall == "NOT_COMPARABLE":
        return "These capsules answer different questions (" + ", ".join(r["dimension"] for r in blocking) + \
               "). Do not compare their numbers."
    if overall == "TIMING_NOT_COMPARABLE":
        return "Same question, but " + "; ".join(r["why"] for r in blocking[:3]) + \
               ". Compare verdicts and quality metrics with care; do not compare latency."
    if overall == "COMPARABLE_WITH_CAUTION":
        return "Comparable, with caveats: " + "; ".join(r["why"] for r in caution[:4]) + "."
    return "Same platform class, workload and experiment: the numbers can be compared directly."
