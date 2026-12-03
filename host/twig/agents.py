"""Agents around the on-target authority.

    user ──► planner (LLM, grounded in the QNX knowledge base)
                │ proposes a Spec
                ▼
             safety (twigd admission control ON the QNX target, deterministic)
                │ accept, or reject with every reason
                └──► planner revises (bounded rounds) ──► operator decides to start

The LLM can only propose. Whether a spec is safe is decided by C code on
the target; the verdict after a run comes from statistics, and the LLM is
only allowed to explain it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .kb import Index, default_index
from .llm import LLM, LLMError, extract_json
from .target import Spec, Target, TwigError, resolve_value


@dataclass
class Turn:
    agent: str
    text: str
    data: dict | None = None


@dataclass
class PlanResult:
    spec: Spec | None
    accepted: bool
    transcript: list[Turn] = field(default_factory=list)


PLANNER_SYSTEM = """You design A/B experiments for QNX-Twig, which runs paired switchback
experiments inside a live QNX real-time loop. Reply with ONE JSON object only:
{"key": flag key, "control": value, "treatment": value, "id": short lowercase id,
 "block_ms": int, "blocks": even int, "washout": int cycles, "guard": int >= 1,
 "seed": int, "rationale": one sentence}
Rules: use only flags and values from the catalog; enum values by variant name;
the control is the current/safer value; keep guard small (2-5) so a bad
variant is rolled back fast. Use the knowledge notes; do not invent QNX APIs."""

ASK_SYSTEM = """You answer questions about QNX 8.0 real-time development and QNX-Twig.
Use ONLY the numbered knowledge notes provided. Cite notes inline as [note-id].
If the notes do not contain the answer, say so plainly instead of guessing.
Never name a QNX function that does not appear in the notes."""

EXPLAIN_SYSTEM = """You explain the result of a QNX-Twig experiment to an engineer.
The verdict is decided by statistics and is final: never contradict it or
re-decide it. In at most 6 sentences: what was compared, effect size with
numbers, latency impact, guardrail events, and the recommended next step.
Cite knowledge notes as [note-id] when you refer to QNX behaviour."""


def catalog_text(cat: dict) -> str:
    rows = []
    for f in cat.get("flags", []):
        dom = (f"variants {f['variants']}" if f["type"] == "enum" else
               f"range {f.get('min')}..{f.get('max')}" if f["type"] == "int" else "true/false")
        cur = f["value"]
        if f["type"] == "enum" and 0 <= cur < len(f.get("variants", [])):
            cur = f["variants"][cur]
        rows.append(f"- {f['key']} ({f['type']}, {dom}); current={cur}; owners={f.get('owners', 0)}")
    return "\n".join(rows) or "(no flags registered)"


class RulePlanner:
    """Offline planner: understands 'KEY: A vs B' / 'A vs B' / 'A against B'
    with optional key=value overrides. Used when no LLM is configured."""
    name = "rule-based"

    def propose(self, request: str, cat: dict, feedback: list[str] | None = None) -> Spec:
        text = request.lower()
        m = re.search(r"([a-z0-9_.-]+)\s+(?:vs\.?|versus|against|over|better than|worse than|than|or)\s+([a-z0-9_.-]+)", text)
        if not m:
            raise LLMError("say what to compare, e.g. 'kalman vs ema' or 'gate: false vs true'")
        a, b = m.group(1), m.group(2)
        flags = cat.get("flags", [])
        named = [f for f in flags if re.search(rf"\b{re.escape(f['key'])}\b", text)]
        cands = named or flags
        flag = next((f for f in cands if resolve_value(f, a) is not None and resolve_value(f, b) is not None), None)
        if not flag:
            raise LLMError(f"no declared flag accepts both '{a}' and '{b}'")
        # The value running now is the control; otherwise "A vs B" means A is new.
        cur = flag["value"]
        control, treatment = (a, b) if resolve_value(flag, a) == cur else (b, a)
        kv = dict(re.findall(r"\b(block_ms|blocks|washout|guard|seed)\s*=\s*(\d+)", text))
        sid = re.sub(r"[^a-z0-9_.-]", "-", f"{flag['key']}-{treatment}")[:23]
        return Spec.from_dict({"key": flag["key"], "control": control, "treatment": treatment, "id": sid,
                               **kv, "rationale": f"compare {treatment} against current {control}"})


class LLMPlanner:
    def __init__(self, llm: LLM, index: Index | None = None, memory=None):
        self.llm, self.index, self.memory = llm, index or default_index(), memory
        self.name = f"llm:{llm.name}"

    def propose(self, request: str, cat: dict, feedback: list[str] | None = None) -> Spec:
        ctx, _ = self.index.context(request + " switchback guardrail admission", k=4)
        user = (f"Flag catalog (live from the QNX target):\n{catalog_text(cat)}\n\n"
                f"Knowledge notes:\n{ctx}\n\nRequest: {request}")
        if self.memory is not None:
            user += ("\n\nAlready decided on this fleet (do not re-test a decided pair unless asked; "
                     "never propose a treatment that tripped the guardrail):\n" + self.memory.context())
        if feedback:
            user += "\n\nYour previous spec was REJECTED by the on-target safety authority:\n- " + \
                    "\n- ".join(feedback) + "\nReturn a corrected JSON spec."
        return Spec.from_dict(extract_json(self.llm.complete(PLANNER_SYSTEM, user)))


def plan(request: str, target: Target, planner, max_rounds: int = 3) -> PlanResult:
    """Negotiate a spec with the target's admission control."""
    cat = target.flags()
    res = PlanResult(None, False, [Turn("user", request)])
    feedback: list[str] | None = None
    for _ in range(max_rounds):
        try:
            spec = planner.propose(request, cat, feedback)
        except (LLMError, KeyError, TypeError, ValueError) as e:
            res.transcript.append(Turn(planner.name, f"could not produce a spec: {e}"))
            return res
        res.spec = spec
        res.transcript.append(Turn(planner.name, spec.rationale or "proposal", {"args": spec.args()}))
        local = spec.problems(cat)
        if local:
            feedback = local
            res.transcript.append(Turn("host-precheck", "rejected", {"reasons": local}))
            continue
        reply = target.validate(spec)
        if reply.get("ok"):
            res.accepted = True
            res.transcript.append(Turn("safety@qnx", "accepted by twigd admission control", reply))
            return res
        feedback = reply.get("reasons") or [reply.get("error", "rejected")]
        res.transcript.append(Turn("safety@qnx", "rejected", {"reasons": feedback}))
    return res


@dataclass
class Answer:
    text: str
    cited: list[str]
    sources: list[dict]
    invalid_citations: list[str]


def _lang(lang: str | None) -> str:
    return f"\n\nWrite the answer in {lang}; keep code, API names and citations unchanged." if lang else ""


def ask(question: str, llm: LLM, index: Index | None = None, k: int = 4, lang: str | None = None,
        search: str | None = None) -> Answer:
    index = index or default_index()
    ctx, hits = index.context(search or question, k)
    if not hits:
        return Answer("The knowledge notes do not cover this question.", [], [], [])
    text = llm.complete(ASK_SYSTEM, f"Knowledge notes:\n{ctx}\n\nQuestion: {question}" + _lang(lang))
    ids = {c.id for c in hits}
    cited = list(dict.fromkeys(re.findall(r"\[([a-z0-9_.-]+)\]", text)))
    return Answer(text, [c for c in cited if c in ids],
                  [{"id": c.id, "title": c.title, "source": c.source} for c in hits],
                  [c for c in cited if c not in ids])


def explain(experiment: dict, llm: LLM, index: Index | None = None, lang: str | None = None) -> str:
    index = index or default_index()
    ctx, _ = index.context("guardrail rollback deadline miss latency switchback verdict", k=3)
    return llm.complete(EXPLAIN_SYSTEM, f"Knowledge notes:\n{ctx}\n\nResult (final):\n"
                        + json.dumps(experiment, indent=1) + _lang(lang))
