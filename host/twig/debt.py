"""Flag-debt scanner: which QNX-Twig flags have done their job and should
become plain code, and where that code is.

Combines three sources of truth: the C sources (what is declared), the live
twigd catalog (what is running, its current value, how many apps own it) and
experiment memory (what has been decided). Read-only; prints a worklist."""
from __future__ import annotations

import os
import re

from .memory import Memory

DECL = re.compile(r'\.key\s*=\s*"([A-Za-z0-9_]+)"')
VARIANTS = re.compile(r'\.variants\s*=\s*\{([^}]*)\}')


def scan(paths: list[str]) -> dict[str, dict]:
    """key -> {file, line, variants, refs:{variant: [file:line,...]}}"""
    files = []
    for p in paths:
        if os.path.isfile(p):
            files.append(p)
        for root, _, names in os.walk(p):
            files += [os.path.join(root, n) for n in names if n.endswith((".c", ".h", ".cc", ".cpp"))]
    decls: dict[str, dict] = {}
    texts = {}
    for f in sorted(set(files)):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                texts[f] = fh.read().splitlines()
        except OSError:
            continue
        for i, line in enumerate(texts[f]):
            m = DECL.search(line)
            if not m:
                continue
            window = " ".join(texts[f][i:i + 3])
            vm = VARIANTS.search(window)
            variants = re.findall(r'"([^"]+)"', vm.group(1)) if vm else []
            decls[m.group(1)] = {"file": f, "line": i + 1, "variants": variants, "refs": {}}
    for d in decls.values():
        for v in d["variants"]:
            sym = re.compile(r"\b" + re.escape(v.upper()) + r"\b")
            d["refs"][v] = [f"{f}:{n + 1}" for f, lines in texts.items() for n, ln in enumerate(lines)
                            if sym.search(ln) and not DECL.search(ln)]
    return decls


def audit(catalog: dict | None, sources: list[str], memory: Memory) -> dict:
    decls = scan(sources) if sources else {}
    live = {f["key"]: f for f in (catalog or {}).get("flags", [])}
    items = []

    def add(kind, key, why, action, where=None, **kw):
        items.append({"kind": kind, "key": key, "why": why, "action": action, "where": where or [], **kw})

    for key, d in decls.items():
        if catalog is not None and key not in live:
            add("not_running", key, "declared in source but no running app registered it",
                "check the app is deployed; otherwise delete the declaration", [f"{d['file']}:{d['line']}"])
    for key, f in live.items():
        loc = [f"{decls[key]['file']}:{decls[key]['line']}"] if key in decls else []
        if f.get("owners", 1) == 0:
            add("orphan", key, "in twigd's table but no app owns it any more", "nothing reads it; drop it", loc)
        names = f.get("variants") or []
        name = lambda v, names=names: names[v] if isinstance(v, int) and 0 <= v < len(names) else v  # noqa: E731
        facts = memory.recall(key)
        decided = {}
        for x in facts:
            decided.setdefault(x["treatment"], memory.decision(key, x["treatment"]))
        for t, dec in decided.items():
            if dec["state"] == "PROVEN" and f["value"] != t:
                add("rollout_pending", key, f"{name(t)} proved better on {', '.join(dec['devices'])} but the "
                    f"flag is still {name(f['value'])}", f"twig rollout {key} {name(t)}", loc, decision=dec["state"])
            elif dec["state"] == "PROVEN" and f["value"] == t and t != f.get("default"):
                add("make_default", key, f"{name(t)} is proven and live everywhere; the flag is now debt",
                    f"make {name(t)} the compiled default, then remove the flag", loc)
            elif dec["state"] in ("BLOCKED",) or all(x["verdict"] == "KEEP_CONTROL" for x in facts if x["treatment"] == t):
                v = name(t)
                refs = decls.get(key, {}).get("refs", {}).get(v, []) if isinstance(v, str) else []
                add("dead_variant", key, f"{v} lost ({dec['state'].lower()}, {sum(dec['counts'].values())} decided "
                    "experiments)", f"delete the {v} code path", loc + refs)
        if not facts and f.get("type") != "enum" and f["value"] == f.get("default"):
            add("untested_knob", key, "never experimented on and still at its default",
                f"experiment once (twig plan 'is a different {key} better?') or hard-code it", loc)
    order = ["rollout_pending", "dead_variant", "make_default", "orphan", "not_running", "untested_knob"]
    items.sort(key=lambda i: (order.index(i["kind"]), i["key"]))
    return {"items": items, "counts": {k: sum(1 for i in items if i["kind"] == k) for k in order}}
