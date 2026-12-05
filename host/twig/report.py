"""Self-contained HTML report (no JS, no network) from a twigd events.jsonl.

Charts follow one encoding: control = series slot 1 (blue), treatment =
slot 2 (orange), outside any experiment = secondary ink; rollbacks use the
reserved critical status colour and always carry a text label. Every mark
has a native hover tooltip; the tables are the accessible view of the data.
"""
from __future__ import annotations

import html
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402

CSS = """
:root{--surface:#fff;--page:#f9f9f9;--ink:#191919;--ink2:#666;--grid:#e7e7e7;--axis:#c2c2c2;
--c:#257de0;--t:#f47230;--crit:#dc3c3d;--good:#006c10}
@media (prefers-color-scheme:dark){:root{--surface:#191919;--page:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;
--grid:#303030;--axis:#474747;--c:#338ced;--t:#e76624;--crit:#dc3c3d;--good:#53c556}}
body{background:var(--page);color:var(--ink);font:14px/1.45 system-ui,sans-serif;margin:0;padding:24px}
main{max-width:1100px;margin:auto}h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}
.sub{color:var(--ink2)}.card{background:var(--surface);border-radius:8px;padding:16px;margin:12px 0}
.tiles{display:flex;gap:12px;flex-wrap:wrap}.tile{background:var(--surface);border-radius:8px;padding:12px 16px;min-width:150px}
.tile b{display:block;font-size:24px;font-variant-numeric:tabular-nums}.tile span{color:var(--ink2);font-size:12px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--grid)}
th{color:var(--ink2);font-weight:500}.legend{color:var(--ink2);font-size:12px;display:flex;gap:16px;margin:4px 0}
.sw{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px;vertical-align:-1px}
svg text{fill:var(--ink2);font-size:11px}.v{font-weight:600}
.SHIP_TREATMENT{color:var(--good)}.REJECT_TREATMENT_GUARDRAIL,.KEEP_CONTROL{color:var(--crit)}
"""


def _e(x) -> str:
    return html.escape(str(x))


def _load(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def _arm_at(events: list[dict]) -> list[tuple[int, str]]:
    """(t, arm) change points: C/T during experiments, '-' otherwise."""
    pts = []
    for e in events:
        if e.get("ev") == "block_start":
            pts.append((e["t"], e["arm"]))
        elif e.get("ev") == "exp_end" or (e.get("ev") == "rollback"):
            pts.append((e["t"], "-"))
    return pts


def nice_ticks(top: float, n: int = 4) -> list[float]:
    """Round tick values (1/2/2.5/5 x 10^k) covering 0..top."""
    if top <= 0:
        return [0.0, 1.0]
    raw = top / n
    mag = 10 ** __import__("math").floor(__import__("math").log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    ticks, v = [], 0.0
    while v < top + step * 0.999:
        ticks.append(round(v, 10))
        v += step
    return ticks


def latency_chart(events: list[dict], width=1040, height=280) -> str:
    wins = [e for e in events if e.get("ev") == "window"]
    if not wins:
        return "<p class='sub'>No telemetry windows in this log.</p>"
    t0 = min(e["t"] for e in events)
    arms = _arm_at(events)
    budget = next((e["budget_ns"] for e in events if e.get("ev") == "client"), None)
    xs = [(w["t"] - t0) / 1e9 for w in wins]
    ys = [w["p99_ns"] / 1e3 for w in wins]
    xmax = max(xs) or 1.0
    # Scale to the data; show the budget line only when it is on a comparable
    # scale, otherwise say so in text rather than flattening the data.
    dmax = max(ys) or 1.0
    show_budget = bool(budget) and budget / 1e3 <= 3 * dmax
    yt = nice_ticks(max(dmax, budget / 1e3 if show_budget else 0) * 1.05)
    xt = nice_ticks(xmax, 6)
    ymax, xmax = yt[-1], max(xmax, xt[-1])
    L, R, T, B = 56, 12, 12, 28
    X = lambda x: L + (width - L - R) * x / xmax
    Y = lambda y: T + (height - T - B) * (1 - y / ymax)
    out = [f"<svg viewBox='0 0 {width} {height}' role='img' aria-label='Per-window p99 cycle time'>"]
    for v in yt:
        out.append(f"<line x1='{L}' x2='{width-R}' y1='{Y(v):.1f}' y2='{Y(v):.1f}' stroke='var(--grid)'/>"
                   f"<text x='{L-6}' y='{Y(v)+4:.1f}' text-anchor='end'>{v:g}</text>")
    out.append(f"<line x1='{L}' x2='{width-R}' y1='{Y(0)}' y2='{Y(0)}' stroke='var(--axis)'/>")
    for v in xt:
        out.append(f"<text x='{X(v):.1f}' y='{height-8}' text-anchor='middle'>{v:g} s</text>")
    if budget and not show_budget:
        out.insert(0, f"<div class='legend'>deadline budget {budget/1e3:.0f} µs is off scale: "
                      f"{budget/1e3/dmax:.0f}× above the highest window p99</div>")
    if show_budget:
        out.append(f"<line x1='{L}' x2='{width-R}' y1='{Y(budget/1e3):.1f}' y2='{Y(budget/1e3):.1f}' "
                   f"stroke='var(--ink2)' stroke-dasharray='4 4'/><text x='{width-R}' y='{Y(budget/1e3)-4:.1f}' "
                   f"text-anchor='end'>budget {budget/1e3:.0f} µs</text>")
    for e in events:
        if e.get("ev") == "rollback":
            x = X((e["t"] - t0) / 1e9)
            out.append(f"<line x1='{x:.1f}' x2='{x:.1f}' y1='{T}' y2='{Y(0)}' stroke='var(--crit)' stroke-width='2'>"
                       f"<title>rollback {_e(e.get('key'))}: {_e(e.get('from'))} → {_e(e.get('to'))}</title></line>"
                       f"<text x='{x + (4 if x < width - 80 else -4):.1f}' y='{T+24}' "
                       f"text-anchor='{'start' if x < width - 80 else 'end'}' style='fill:var(--crit)'>rollback</text>")
    j = 0
    arm = "-"
    for w, x, y in zip(wins, xs, ys, strict=True):
        while j < len(arms) and arms[j][0] <= w["t_start"]:
            arm = arms[j][1]
            j += 1
        col = {"C": "var(--c)", "T": "var(--t)"}.get(arm, "var(--ink2)")
        out.append(f"<circle cx='{X(x):.1f}' cy='{Y(y):.1f}' r='4' fill='{col}' stroke='var(--surface)' stroke-width='2'>"
                   f"<title>{_e(w['app'])} t={x:.2f}s p99={y:.1f} µs misses={w['misses']}/{w['cycles']} "
                   f"arm={arm}</title></circle>")
    out.append(f"<text x='{L}' y='{T-2}' text-anchor='start'>µs</text></svg>")
    return "".join(out)


def metric_chart(exp_blocks: list[dict], width=1040, height=180) -> str:
    if not exp_blocks:
        return ""
    vals = [b["metric_mean"] for b in exp_blocks]
    ticks = nice_ticks(max(vals) * 1.05 or 1.0, 3)
    top = ticks[-1]
    L, R, T, B = 56, 12, 8, 22
    n = len(exp_blocks)
    bw = (width - L - R) / n
    out = [f"<svg viewBox='0 0 {width} {height}' role='img' aria-label='Quality metric per block'>"]
    base = height - B
    for v in ticks:
        y = base - (base - T) * v / top
        out.append(f"<line x1='{L}' x2='{width-R}' y1='{y:.1f}' y2='{y:.1f}' stroke='var(--grid)'/>"
                   f"<text x='{L-6}' y='{y+4:.1f}' text-anchor='end'>{v:g}</text>")
    for i, b in enumerate(exp_blocks):
        h = (base - T) * b["metric_mean"] / top
        col = "var(--c)" if b["arm"] == "C" else "var(--t)"
        x = L + i * bw + 1
        out.append(f"<rect x='{x:.1f}' y='{base-h:.1f}' width='{max(bw-2,1):.1f}' height='{h:.1f}' rx='2' fill='{col}'>"
                   f"<title>block {b['block']} ({'control' if b['arm']=='C' else 'treatment'}) "
                   f"metric={b['metric_mean']:.4g} p99={b['p99_ns']/1e3:.1f} µs"
                   f"{' partial' if b['partial'] else ''}</title></rect>")
    out.append(f"<line x1='{L}' x2='{width-R}' y1='{base}' y2='{base}' stroke='var(--axis)'/></svg>")
    return "".join(out)


def render(events_path: str, title: str = "QNX-Twig experiment report", transcript: list | None = None) -> str:
    events = _load(events_path)
    s = ta.summarise(events_path)
    start = next((e for e in events if e.get("ev") == "twigd_start"), {})
    rb = s["rollback_latency_us"]
    aa = s["aa_calibration"]
    exps = s["experiments"]
    tiles = [("experiments", len(exps)),
             ("guardrail rollbacks", sum(1 for e in events if e.get("ev") == "rollback")),
             ("max rollback latency", f"{rb['max']:.0f} µs" if rb["max"] is not None else "–"),
             ("A/A false positives", f"{aa['false_positives']}/{aa['n']}" if aa["n"] else "–"),
             ("windows lost (applications)", sum(x["windows_dropped"] for a, x in s.get("by_app", {}).items()
                                                 if a != "twigbench"))]
    h = [f"<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
         f"<title>{_e(title)}</title><style>{CSS}</style><main><h1>{_e(title)}</h1>"
         f"<div class='sub'>twigd {_e(start.get('version', '?'))} · name {_e(start.get('name', '?'))} · "
         f"tick {_e(start.get('tick_ms', '?'))} ms · source {_e(os.path.basename(events_path))}</div>"
         "<div class='tiles'>" + "".join(f"<div class='tile'><b>{_e(v)}</b><span>{_e(k)}</span></div>" for k, v in tiles) +
         "</div><h2>Per-window p99 cycle time</h2><div class='card'><div class='legend'>"
         "<span><i class='sw' style='background:var(--c)'></i>control</span>"
         "<span><i class='sw' style='background:var(--t)'></i>treatment</span>"
         "<span><i class='sw' style='background:var(--ink2)'></i>no experiment</span>"
         "<span style='color:var(--crit)'>│ rollback</span></div>" + latency_chart(events) + "</div>"
         "<h2>Experiments</h2><div class='card'><table><tr><th>id</th><th>flag</th><th>C → T</th><th>pairs</th>"
         "<th>metric Δ</th><th>p</th><th>p (always-valid)</th><th>p99 C → T</th><th>verdict</th></tr>"]
    for r in exps:
        m, l = r.get("metric", {}), r.get("latency_p99", {})
        f = lambda v, fmt: fmt % v if isinstance(v, (int, float)) else "–"
        h.append(f"<tr><td>{_e(r['id'])}</td><td>{_e(r['key'])}</td><td>{_e(r.get('control_name', r['control']))} → {_e(r.get('treatment_name', r['treatment']))}</td>"
                 f"<td>{r['pairs']}</td><td>{f(m.get('delta_pct'), '%+.1f %%')}</td><td>{ta.fmt_p(m.get('p'))}</td>"
                 f"<td>{ta.fmt_p(m.get('p_always_valid'))}</td>"
                 f"<td>{f(l.get('control_ns', 0)/1e3 if l else None, '%.1f')} → {f(l.get('treatment_ns', 0)/1e3 if l else None, '%.1f')} µs</td>"
                 f"<td class='v {_e(r['verdict'])}'>{_e(r['verdict'])}</td></tr>")
    h.append("</table></div>")
    loaded = ta.load(events_path)[0]
    for r in exps:
        blocks = sorted(loaded[r["id"]].blocks, key=lambda b: b["block"])
        if blocks:
            h.append(f"<h2>{_e(r['id'])}: quality metric per block (lower is better)</h2><div class='card'>"
                     "<div class='legend'><span><i class='sw' style='background:var(--c)'></i>control</span>"
                     "<span><i class='sw' style='background:var(--t)'></i>treatment</span></div>"
                     + metric_chart(blocks) + "</div>")
    rbs = [e for e in events if e.get("ev") in ("rollback", "rollback_applied")]
    if rbs:
        h.append("<h2>Guardrail events</h2><div class='card'><table><tr><th>event</th><th>app</th><th>detail</th></tr>")
        for e in rbs:
            d = (f"{e.get('key')}: {e.get('from')} → {e.get('to')}, {e.get('window_misses')} misses, handler prio {e.get('handler_prio', '–')}"
                 if e["ev"] == "rollback" else f"applied after {e.get('latency_us')} µs (decided after {e.get('detect_us')} µs)")
            h.append(f"<tr><td>{_e(e['ev'])}</td><td>{_e(e.get('app'))}</td><td>{_e(d)}</td></tr>")
        h.append("</table></div>")
    if transcript:
        h.append("<h2>Planning transcript</h2><div class='card'><table><tr><th>agent</th><th>message</th></tr>")
        for t in transcript:
            h.append(f"<tr><td>{_e(t['agent'])}</td><td>{_e(t['text'])}"
                     f"{'<br><code>' + _e(json.dumps(t['data'])) + '</code>' if t.get('data') else ''}</td></tr>")
        h.append("</table></div>")
    h.append("<p class='sub'>Generated by QNX-Twig host tooling. Hover any mark for exact values.</p></main></html>")
    return "".join(h)
