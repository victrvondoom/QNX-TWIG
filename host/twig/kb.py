"""Tiny BM25 retrieval over the curated knowledge notes in host/kb/.

Each `## id: Title` section is one chunk with a `Source:` line. Tokens keep
identifiers such as MsgSendPulse or _PULSE_CODE_DISCONNECT intact (and also
split them) so API names match exactly.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass

KB_DIR = os.path.join(os.path.dirname(__file__), "..", "kb")
_STOP = set("a an and are as at be by for from how i in is it of on or the to what when which with "
            "do does can should my our we you your this that".split())


@dataclass
class Chunk:
    id: str
    title: str
    source: str
    text: str


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        lw = w.lower()
        if lw not in _STOP:
            out.append(lw)
        parts = [p.lower() for p in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", w)]
        out.extend(p for p in parts if len(p) > 2 and p != lw and p not in _STOP)
    return out


def load(directory: str = KB_DIR) -> list[Chunk]:
    chunks = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".md"):
            continue
        with open(os.path.join(directory, name), encoding="utf-8") as f:
            text = f.read()
        for sec in re.split(r"^## ", text, flags=re.M)[1:]:
            head, _, body = sec.partition("\n")
            cid, _, title = head.partition(":")
            m = re.search(r"^Source:\s*(\S+)", body, flags=re.M)
            body = re.sub(r"^Source:.*\n?", "", body, flags=re.M).strip()
            chunks.append(Chunk(cid.strip(), title.strip(), m.group(1) if m else "", body))
    return chunks


class Index:
    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75):
        self.chunks = chunks
        self.k1, self.b = k1, b
        self.docs = [Counter(tokens(c.title + " " + c.title + " " + c.text)) for c in chunks]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lens) / max(1, len(self.lens))
        df = Counter(t for d in self.docs for t in d)
        n = len(chunks)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def search(self, query: str, k: int = 4) -> list[tuple[float, Chunk]]:
        q = tokens(query)
        scored = []
        for i, d in enumerate(self.docs):
            s = 0.0
            for t in q:
                f = d.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg))
            if s > 0:
                scored.append((s, self.chunks[i]))
        scored.sort(key=lambda x: -x[0])
        return scored[:k]

    def context(self, query: str, k: int = 4) -> tuple[str, list[Chunk]]:
        hits = [c for _, c in self.search(query, k)]
        return "\n\n".join(f"[{c.id}] {c.title} ({c.source})\n{c.text}" for c in hits), hits


_default: Index | None = None


def default_index() -> Index:
    global _default
    if _default is None:
        _default = Index(load())
    return _default
