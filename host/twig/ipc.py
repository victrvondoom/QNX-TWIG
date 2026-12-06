"""IPC reconstruction from QNX traceprinter text: MsgSend -> MsgReceive -> MsgReply.

Independent of kev.py's timeline model (it reads the same traceprinter format
but keeps the message calls kev.py discards). Every transaction carries the
1-based line numbers of the events it was built from, so a finding can be
checked against the original trace. Anything not provable from the lines is
reported as unanswered/unmatched, never guessed.
"""
from __future__ import annotations
import re, collections

_LINE = re.compile(r"^t:0x([0-9a-fA-F]+)\s+CPU:(\d+)\s+(\w+)\s*:(\S+)\s*(.*)$")
_TH = re.compile(r"pid:(-?\d+)\s+tid:(-?\d+)\s+priority:(-?\d+)")
_RCV = re.compile(r"rcvid:0x([0-9a-fA-F]+)")
_INFO = re.compile(r"info->pid:(-?\d+)\s+info->tid:(-?\d+)")
_COID = re.compile(r"coid:(0x[0-9a-fA-F]+|-?\d+)")


def _kind(name: str) -> str:
    n = name.split("/")[0]
    if n.startswith("MSG_SENDPULSE") or n.startswith("MSG_DELIVER_EVENT"):
        return "pulse"
    if n.startswith("MSG_SEND"):
        return "send"
    if n.startswith("MSG_RECEIVE") and "PULSE" not in n:
        return "receive"
    if n.startswith("MSG_REPLY") or n.startswith("MSG_ERROR"):
        return "reply"
    return ""


def reconstruct(lines, cps: int = 0) -> dict:
    """Return {transactions, unanswered, chains, two_way_waits, stats}."""
    run: dict[int, tuple] = {}                  # cpu -> (pid, tid, prio)
    pend: dict[tuple, dict] = {}                # client (pid,tid) -> open transaction
    byrcv: dict[tuple, dict] = {}               # (server pid, rcvid) -> transaction
    done, pulses = [], 0
    for n, raw in enumerate(lines, 1):
        m = _LINE.match(raw.rstrip("\r\n"))
        if not m:
            continue
        t, cpu, cls, name, rest = int(m.group(1), 16), int(m.group(2)), m.group(3), m.group(4), m.group(5)
        if cls == "THREAD" and name == "THRUNNING":
            th = _TH.search(rest)
            if th:
                run[cpu] = (int(th.group(1)), int(th.group(2)), int(th.group(3)))
            continue
        if cls not in ("KER_CALL", "KER_EXIT"):
            continue
        k = _kind(name)
        who = run.get(cpu)
        if not k or who is None:
            continue
        if k == "pulse" and cls == "KER_CALL":
            pulses += 1
        elif k == "send" and cls == "KER_CALL":
            c = _COID.search(rest)
            pend[who[:2]] = {"client": {"pid": who[0], "tid": who[1], "prio": who[2]}, "coid": c.group(1) if c else None,
                             "t_send": t, "lines": [n], "parent": None}
        elif k == "receive" and cls == "KER_EXIT":
            r, i = _RCV.search(rest), _INFO.search(rest)
            if not r or int(r.group(1), 16) == 0 or not i:
                continue                                    # pulse or error return: no client
            cl = (int(i.group(1)), int(i.group(2)))
            tx = pend.get(cl)
            if tx and "t_recv" not in tx:
                tx.update(t_recv=t, rcvid=int(r.group(1), 16), server={"pid": who[0], "tid": who[1], "prio": who[2]})
                tx["lines"].append(n)
                byrcv[(who[0], tx["rcvid"])] = tx
        elif k == "reply" and cls == "KER_CALL":
            r = _RCV.search(rest)
            tx = byrcv.pop((who[0], int(r.group(1), 16)), None) if r else None
            if tx:
                tx["t_reply"] = t
                tx["lines"].append(n)
                pend.pop((tx["client"]["pid"], tx["client"]["tid"]), None)
                done.append(tx)
    ns = (lambda c: c * 1e9 / cps) if cps else (lambda c: float(c))
    unit = "ns" if cps else "cycles"
    for tx in done:
        tx["reply_latency"] = ns(tx["t_reply"] - tx["t_send"])
        tx["server_hold"] = ns(tx["t_reply"] - tx["t_recv"])
        tx["queue_wait"] = ns(tx["t_recv"] - tx["t_send"])
        tx["inherited"] = tx["server"]["prio"] != tx["client"]["prio"] and tx["server"]["prio"] >= tx["client"]["prio"]
    # nested = a transaction whose client is the server thread of another one open at t_send
    for tx in done:
        for outer in done:
            if outer is not tx and outer["server"]["pid"] == tx["client"]["pid"] and outer["server"]["tid"] == tx["client"]["tid"] \
                    and outer["t_recv"] <= tx["t_send"] <= outer["t_reply"]:
                tx["parent"] = outer["lines"][0]
                break
    edges = collections.defaultdict(lambda: {"n": 0, "max_latency": 0.0, "total_latency": 0.0})
    for tx in done:
        e = edges[(tx["client"]["pid"], tx["server"]["pid"])]
        e["n"] += 1
        e["total_latency"] += tx["reply_latency"]
        e["max_latency"] = max(e["max_latency"], tx["reply_latency"])
    two_way = sorted({(a, b) for (a, b) in edges if (b, a) in edges and a < b})
    unanswered = [{"client": v["client"], "t_send": v["t_send"], "lines": v["lines"]} for v in pend.values()]
    return {"unit": unit, "transactions": done, "unanswered": unanswered,
            "edges": [{"client_pid": a, "server_pid": b, **v} for (a, b), v in sorted(edges.items())],
            "two_way_pairs": two_way, "pulses": pulses,
            "stats": {"transactions": len(done), "unanswered": len(unanswered), "nested": sum(1 for t in done if t["parent"])}}
