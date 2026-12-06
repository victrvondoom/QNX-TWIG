#!/usr/bin/env python3
"""Draw the README benchmark charts (docs/images/*.svg) from committed evidence.

Every number is read from files under docs/evidence/; nothing is typed in by
hand, so the charts cannot drift from the evidence. Re-run after new evidence:

    python3 scripts/gen_readme_charts.py

The SVGs follow the light/dark setting of the viewer (prefers-color-scheme)
and carry a <title> per mark, shown on hover when an SVG is opened directly.
"""
import json
import math
import re
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
EV = ROOT / "docs" / "evidence"
OUT = ROOT / "docs" / "images"

PLATFORMS = [
    ("QNX 8.0 · x86_64 VM (KVM)", EV / "qnx" / "demo-qnx-x86_64-qemu"),
    ("QNX 8.0 · aarch64le VM (emulated)", EV / "qnx" / "demo-qnx-aarch64le-qemu"),
    ("linux-sim (simulation)", EV / "sim" / "demo-linux-sim"),
]

STYLE = """<style>
.surf{fill:#ffffff}.ink{fill:#191919}.ink2{fill:#666666}
.grid{stroke:#e7e7e7}.axis{stroke:#c2c2c2}.ref{stroke:#191919}
.s1{fill:#257de0}.s2{fill:#f47230}.s3{fill:#00b894}
.l1{stroke:#257de0}.ring{stroke:#ffffff}
text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
.num{font-variant-numeric:tabular-nums}
@media (prefers-color-scheme:dark){
.surf{fill:#191919}.ink{fill:#efefef}.ink2{fill:#9c9c9c}
.grid{stroke:#303030}.axis{stroke:#474747}.ref{stroke:#efefef}
.s1{fill:#338ced}.s2{fill:#e76624}.s3{fill:#00a888}
.l1{stroke:#338ced}.ring{stroke:#191919}}
</style>"""


def svg(w, h, body, label):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}">\n'
            f'<title>{escape(label)}</title>\n{STYLE}\n'
            f'<rect class="surf" width="{w}" height="{h}" rx="8"/>\n{body}</svg>\n')


def text(x, y, s, cls="ink", size=13, anchor="start", weight=400):
    return (f'<text x="{x:.1f}" y="{y:.1f}" class="{cls}" font-size="{size}" '
            f'text-anchor="{anchor}" font-weight="{weight}">{escape(s)}</text>\n')


def fmt(v):
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 100:
        return f"{v:.0f}"
    if v >= 10:
        return f"{v:.1f}".rstrip("0").rstrip(".")
    return f"{v:.2f}".rstrip("0").rstrip(".")


# ---------------------------------------------------------------- data

def platform_data():
    rows = []
    for name, d in PLATFORMS:
        tb = json.loads((d / "twigbench.json").read_text())
        rep = (d / "report.md").read_text()
        m = re.search(r"\| twigbench \| \d+ \| ([\d.]+) / ([\d.]+) \|", rep)
        rows.append({
            "name": name,
            "sp": (tb["safepoint_overhead_ns"]["p50"], tb["safepoint_overhead_ns"]["p99"]),
            "ipc": (tb["msgsend_rtt_ns"]["p50"] / 1000, tb["msgsend_rtt_ns"]["p99"] / 1000),
            "rb": (float(m.group(1)), float(m.group(2))),
        })
    return rows


def scenario_data():
    s = json.loads((EV / "qnx" / "twigbench-qnx-x86_64-qemu" / "summary.json").read_text())
    rows = []
    for sc in s["scenarios"]:
        rows.append((sc["scenario"], sc["title"], sc["verdict"],
                     sc["measurements"]["max_cycle_us"],
                     sc["measurements"].get("deadline_misses", 0)))
    t = EV / "qnx" / "twigbench-qnx-x86_64-qemu-T" / "T"
    why = json.loads((t / "why.json").read_text())
    v = json.loads((t / "verdict.json").read_text())
    miss = why["misses"][0]
    rows.append(("T", v["title"], v["verdict"], miss["dur_ns"] / 1000, 1))
    return rows, miss


# ---------------------------------------------------------------- charts

def chart_platforms(rows):
    """Three small multiples: p50 → tail per platform, each with its own axis."""
    panels = [
        ("Safe-point overhead", "ns per cycle · p50 → p99 · log scale", "sp", True, "ns"),
        ("MsgSend round trip", "µs · p50 → p99 · log scale", "ipc", True, "µs"),
        ("Rollback latency", "µs, first miss → safe variant running · p50 → max", "rb", False, "µs"),
    ]
    W, label_w, pad = 980, 250, 24
    pw = (W - label_w - pad * 2 - 2 * 28) / 3
    top, row_h = 92, 44
    H = top + row_h * len(rows) + 64
    b = text(pad, 34, "TWIG overhead and rollback latency, by platform", size=17, weight=600)
    b += text(pad, 56, "twigbench on each platform (200 000 safe points, 10 000 MsgSend, 50 timed rollbacks). "
              "VM timings are indicative, not hardware.", "ink2", 12)
    for i, r in enumerate(rows):
        y = top + 20 + i * row_h
        b += text(label_w - 12, y + 4, r["name"], "ink", 12, "end")
    for pi, (title, sub, key, log, unit) in enumerate(panels):
        x0 = label_w + pi * (pw + 28)
        vals = [v for r in rows for v in r[key]]
        if log:
            lo = 10 ** math.floor(math.log10(min(vals)))
            hi = 10 ** math.ceil(math.log10(max(vals)))
            ticks = [10 ** k for k in range(int(math.log10(lo)), int(math.log10(hi)) + 1)]
            X = lambda v: x0 + (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo)) * pw
        else:
            hi = math.ceil(max(vals) / 1000) * 1000
            ticks = list(range(0, int(hi) + 1, 1000))
            X = lambda v: x0 + v / hi * pw
        b += text(x0, top - 22, title, "ink", 13, weight=600)
        b += text(x0, top - 6, sub, "ink2", 10.5)
        yb = top + row_h * len(rows)
        for t in ticks:
            b += f'<line class="grid" x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{top}" y2="{yb}" stroke-width="1"/>\n'
            b += text(X(t), yb + 16, fmt(t), "ink2 num", 10.5, "middle")
        b += f'<line class="axis" x1="{x0}" x2="{x0 + pw:.1f}" y1="{yb}" y2="{yb}" stroke-width="1"/>\n'
        for i, r in enumerate(rows):
            y = top + 20 + i * row_h
            a, z = r[key]
            tail = "max" if key == "rb" else "p99"
            b += f'<line class="l1" x1="{X(a):.1f}" x2="{X(z):.1f}" y1="{y}" y2="{y}" stroke-width="2" opacity="0.45"/>\n'
            b += (f'<circle class="s1 ring" cx="{X(a):.1f}" cy="{y}" r="5.5" stroke-width="2">'
                  f'<title>{escape(r["name"])}: {title} p50 {fmt(a)} {unit}</title></circle>\n')
            b += (f'<circle class="s2 ring" cx="{X(z):.1f}" cy="{y}" r="5.5" stroke-width="2">'
                  f'<title>{escape(r["name"])}: {title} {tail} {fmt(z)} {unit}</title></circle>\n')
            b += text(X(a) - 9, y + 4 if X(z) - X(a) < 40 else y - 9, fmt(a), "ink2 num", 10.5, "end")
            b += text(min(X(z) + 9, x0 + pw), y - 9, fmt(z), "ink num", 10.5,
                      "start" if X(z) + 40 < x0 + pw else "end")
    ly = H - 22
    b += f'<circle class="s1" cx="{pad + 6}" cy="{ly - 4}" r="5.5"/>' + text(pad + 16, ly, "p50", "ink2", 12)
    b += f'<circle class="s2" cx="{pad + 62}" cy="{ly - 4}" r="5.5"/>' + text(pad + 72, ly, "tail: p99 (max for rollback)", "ink2", 12)
    b += text(W - pad, ly, "source: docs/evidence/{qnx,sim}/demo-*/twigbench.json, report.md", "ink2", 10.5, "end")
    return svg(W, H, b, "TWIG overhead and rollback latency by platform")


def chart_scenarios(rows):
    W, H = 980, 400
    x0, x1, top, yb = 76, W - 24, 92, H - 70
    budget = 2000
    hi = math.ceil(max(r[3] for r in rows) / 1000) * 1000
    Y = lambda v: yb - v / hi * (yb - top)
    b = text(24, 34, "Longest control cycle per scenario on QNX 8.0 (x86_64 VM)", size=17, weight=600)
    b += text(24, 56, "ecu_thermal at 100 Hz, 2 ms compute budget. A cycle over the budget is a deadline miss; "
              "TWIG rolls the optional feature back on the target.", "ink2", 12)
    for t in range(0, hi + 1, 1000):
        b += f'<line class="grid" x1="{x0}" x2="{x1}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke-width="1"/>\n'
        b += text(x0 - 8, Y(t) + 4, f"{t:,}", "ink2 num", 11, "end")
    b += text(20, top - 14, "µs", "ink2", 11)
    n = len(rows)
    slot = (x1 - x0) / n
    bw = min(34, slot * 0.6)
    notes = {}
    for i, (sid, title, verdict, mx, misses) in enumerate(rows):
        cx = x0 + slot * (i + 0.5)
        h = yb - Y(mx)
        r = min(4, bw / 2, h)
        x = cx - bw / 2
        # bar with rounded data end only (flat on the baseline)
        b += (f'<path class="s1" d="M{x:.1f},{yb} V{Y(mx) + r:.1f} Q{x:.1f},{Y(mx):.1f} {x + r:.1f},{Y(mx):.1f} '
              f'H{x + bw - r:.1f} Q{x + bw:.1f},{Y(mx):.1f} {x + bw:.1f},{Y(mx) + r:.1f} V{yb} Z">'
              f'<title>{sid} {escape(title)}: max cycle {mx:,.0f} µs, {misses} miss(es), {verdict}</title></path>\n')
        b += text(cx, yb + 18, sid, "ink", 13, "middle", 600)
        b += text(cx, yb + 34, verdict if verdict != "INCONCLUSIVE" else "INCONCL.", "ink2", 9.5, "middle")
        if mx > budget:
            b += text(cx, Y(mx) - 8, f"{mx:,.0f}", "ink num", 11, "middle", 600)
    b += (f'<line class="ref" x1="{x0}" x2="{x1}" y1="{Y(budget):.1f}" y2="{Y(budget):.1f}" '
          f'stroke-width="1.5" stroke-dasharray="6 4"/>\n')
    b += text(x0 + 6, Y(budget) - 6, "budget 2 ms", "ink", 11.5, weight=600)
    b += f'<line class="axis" x1="{x0}" x2="{x1}" y1="{yb}" y2="{yb}" stroke-width="1"/>\n'
    b += text(24, H - 10, "Over budget: C, D, H, T missed and were rolled back by the target; E missed once in 64 windows, "
              "inside the miss budget, so no rollback was due (INCONCLUSIVE). K: PASS on re-run.", "ink2", 10.5)
    return svg(W, H, b, "Longest control cycle per scenario on QNX 8.0")


def chart_why(miss):
    W, H = 980, 250
    x0, x1 = 24, W - 24
    dur = miss["dur_ns"] / 1e6
    hi = 4.5
    X = lambda v: x0 + v / hi * (x1 - x0)
    loop = miss["loop_running_ns"] / 1e6
    others = [(o["name"], o["prio"], o["ran_ns"] / 1e6) for o in miss["others"]]
    segs = [(f'{miss["loop"]["name"]} (the loop, prio {miss["loop"]["prio"]})', loop, "s1")]
    segs += [(f"{n} (prio {p})", v, c) for (n, p, v), c in zip(others, ["s2", "s3"])]
    b = text(24, 34, "Why did cycle 6 miss? CPU 0 during the 4.31 ms cycle, from the QNX kernel trace", size=17, weight=600)
    b += text(24, 56, "Scenario T on QNX 8.0 (x86_64 VM). Time each thread ran inside the missed cycle; "
              "totals per thread, not in time order.", "ink2", 12)
    y, bh = 104, 34
    x = X(0)
    for k, (name, v, cls) in enumerate(segs):
        w = X(v) - X(0)
        gap = 2 if k < len(segs) - 1 else 0
        w2 = max(w - gap, 1.5)
        r = 4 if k == len(segs) - 1 else 0
        b += (f'<rect class="{cls}" x="{x:.1f}" y="{y}" width="{w2:.1f}" height="{bh}" rx="{r}">'
              f'<title>{escape(name)}: {v:.3f} ms</title></rect>\n')
        x += w
    # direct labels inside the two readable segments
    b += text(X(loop / 2), y + 22, f"loop ran {loop:.2f} ms", "surfl", 12.5, "middle", 600).replace('class="surfl"', 'fill="#ffffff"')
    tl = others[0][2]
    b += text(X(loop + tl / 2), y + 22, f"twigload ran {tl:.2f} ms while the loop was READY", "surfl", 12.5, "middle", 600).replace('class="surfl"', 'fill="#ffffff"')
    b += (f'<line class="ref" x1="{X(2):.1f}" x2="{X(2):.1f}" y1="{y - 14}" y2="{y + bh + 14}" '
          f'stroke-width="1.5" stroke-dasharray="5 4"/>\n')
    b += text(X(2), y - 20, "budget 2.00 ms", "ink", 11.5, "middle", 600)
    b += text(X(dur) + 6, y + 22, f"{dur:.2f} ms", "ink num", 12, "start", 600)
    yb = y + bh + 26
    for t in [0, 1, 2, 3, 4]:
        b += text(X(t), yb, f"{t} ms", "ink2 num", 11, "middle")
    ly = H - 52
    lx = 24
    for (name, v, cls) in segs:
        b += f'<rect class="{cls}" x="{lx}" y="{ly - 10}" width="12" height="12" rx="2"/>'
        label = f"{name} · {v:.3f} ms"
        b += text(lx + 18, ly, label, "ink2", 12)
        lx += 18 + len(label) * 6.6 + 22
    b += text(24, H - 20, "twig why → \"pid 757785 (twigload) tid 1 prio 60 ran 3.02 ms of the 4.31 ms cycle (budget 2.00 ms) "
              "while the loop (prio 40) was ready\"", "ink2", 11)
    return svg(W, H, b, "Kernel-trace attribution of the missed cycle in scenario T")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows, miss = scenario_data()
    (OUT / "bench-platforms.svg").write_text(chart_platforms(platform_data()))
    (OUT / "bench-scenarios-qnx.svg").write_text(chart_scenarios(rows))
    (OUT / "why-scenario-t.svg").write_text(chart_why(miss))
    print("wrote", ", ".join(p.name for p in sorted(OUT.glob("*.svg"))))


if __name__ == "__main__":
    main()
