"""mkifs buildfile audit (a documented SUBSET of the buildfile language; anything else makes the verdict INCONCLUSIVE).

Understood: comments (#), `[attr attr=val ...] dest = src`, `[attr] dest` (file by name), `dest = { ... }` content blocks
(.script/.bootstrap), `[...]` attribute-only lines, blank lines. Everything else is listed in `unsupported`.
Checks (ids are ours): BF001 no bootstrap/script, BF002 source file not found, BF003 world-writable permissions,
BF004 ELF machine differs from the image's `virtual=` architecture, BF005 duplicate destination, BF006 image over size budget,
BF007 unbalanced block. Not validated here: whether mkifs itself accepts the file (needs the SDP).
"""
from __future__ import annotations
import os, re

from .build import elf_machine

_ATTR = re.compile(r"^\[([^\]]*)\]\s*(.*)$")


def parse(text: str) -> dict:
    entries, unsupported, depth, block = [], [], 0, None
    glob_attrs = {}
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip() if depth == 0 else raw.strip()
        if depth:
            if line == "}":
                depth, block = 0, None
            elif "{" in line:
                unsupported.append({"line": no, "text": raw.strip(), "why": "nested block"})
            else:
                block["lines"].append(line)
            continue
        if not line:
            continue
        attrs = {}
        m = _ATTR.match(line)
        if m:
            for a in m.group(1).split():
                k, _, v = a.partition("=")
                attrs[k] = v or True
            line = m.group(2).strip()
            if not line:
                glob_attrs.update(attrs)               # attribute-only line applies to the following entries
                continue
        if line.endswith("{"):
            dest = line[:-1].strip().rstrip("=").strip()
            block = {"line": no, "dest": dest, "attrs": {**glob_attrs, **attrs}, "kind": "block", "lines": []}
            entries.append(block)
            depth = 1
            continue
        if "=" in line:
            dest, _, src = (x.strip() for x in line.partition("="))
        elif re.fullmatch(r"[\w./+-]+", line):
            dest, src = line, os.path.basename(line)
        else:
            unsupported.append({"line": no, "text": raw.strip(), "why": "unrecognised statement"})
            continue
        if not dest or not src:
            unsupported.append({"line": no, "text": raw.strip(), "why": "empty destination or source"})
            continue
        entries.append({"line": no, "dest": dest, "src": src, "attrs": {**glob_attrs, **attrs}, "kind": "file"})
    return {"entries": entries, "unsupported": unsupported, "unclosed": depth != 0, "global_attrs": glob_attrs}


def audit(text: str, search: list[str] = (), budget_bytes: int | None = None) -> dict:
    ast = parse(text)
    f = []
    add = lambda rule, sev, line, msg: f.append({"rule": rule, "severity": sev, "line": line, "message": msg})
    files = [e for e in ast["entries"] if e["kind"] == "file"]
    blocks = {e["dest"] for e in ast["entries"] if e["kind"] == "block"}
    if ast["unclosed"]:
        add("BF007", "error", ast["entries"][-1]["line"] if ast["entries"] else 0, "block opened with { is never closed")
    if ".bootstrap" not in blocks and not any(".bootstrap" == e["dest"] for e in files) and ".script" not in blocks:
        add("BF001", "error", 0, "no .bootstrap or .script entry: the image has nothing to start")
    arch = next((e["attrs"].get("virtual") for e in ast["entries"] if e["attrs"].get("virtual")), None) or ast["global_attrs"].get("virtual")
    arch = arch.split(",")[0] if isinstance(arch, str) else None
    seen, total = {}, 0
    for e in files:
        if e["dest"] in seen:
            add("BF005", "error", e["line"], f"{e['dest']} already defined at line {seen[e['dest']]}")
        seen[e["dest"]] = e["line"]
        a = e["attrs"].get("perms")
        if isinstance(a, str) and re.fullmatch(r"0?[0-7]{3,4}", a) and int(a[-1]) & 2:
            add("BF003", "warning", e["line"], f"{e['dest']}: world-writable permissions {a}")
        src = e["src"]
        if e["attrs"].get("type") == "link" or src.startswith("/dev/") or e["dest"].startswith("/dev/"):
            continue
        cands = [src] + [os.path.join(d, src) for d in search] if not os.path.isabs(src) else [src]
        hit = next((c for c in cands if os.path.isfile(c)), None)
        if not hit:
            add("BF002", "error" if search else "warning", e["line"], f"{src}: not found" + ("" if search else " (no --search path given)"))
            continue
        total += os.path.getsize(hit)
        mach = elf_machine(hit)
        want = {"x86_64": "x86_64", "aarch64le": "aarch64", "x86": "x86"}.get(arch or "")
        if mach and want and mach != want:
            add("BF004", "error", e["line"], f"{src} is ELF {mach} but the image is virtual={arch}")
    if budget_bytes is not None and total > budget_bytes:
        add("BF006", "error", 0, f"files total {total} bytes, budget {budget_bytes}")
    verdict = "INCONCLUSIVE" if ast["unsupported"] else ("FAIL" if any(x["severity"] == "error" for x in f) else "PASS")
    return {"verdict": verdict, "findings": f, "unsupported": ast["unsupported"], "files": len(files), "bytes": total, "arch": arch,
            "note": "subset parser; mkifs acceptance is not verified here" + ("; unsupported statements present, so no PASS is given" if ast["unsupported"] else "")}
