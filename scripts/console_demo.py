#!/usr/bin/env python3
"""Live console in one command, with a real experiment waiting for you.

    scripts/console-demo.sh                       # http://127.0.0.1:8765/
    docker run --rm -p 8765:8765 twig console     # the same, from the Docker image

What it sets up, in a fresh store under results/console-demo/<stamp>/:
  * three people: ana (approver), omar (operator), vic (viewer). Their sign-in
    tokens are printed here and written to tokens.txt (mode 600). They never
    go in a URL: you paste one into the sign-in page.
  * the committed linux-sim demo ledger as a dataset, and three SYNTHETIC
    received capsules built from it (the same seed the browser check uses).
  * a console against ONE SIMULATED target (target/sim is not QNX; the console
    labels it as simulated wherever it appears).
  * omar asks "is kalman better than ema?". The planner turns it into an
    experiment, which stops at the approval step: nothing reaches the target
    until you sign in as ana and approve it. Nothing is approved for you.

Ctrl-C stops the server. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = os.path.join(ROOT, "host")
EV = os.path.join(ROOT, "docs", "evidence", "sim", "demo-linux-sim", "events.jsonl")
ASK = "is kalman better than ema?"


def seed(home: str) -> dict:
    """Users, the linux-sim ledger as a dataset, three synthetic capsules; same as scripts/ui-exchange-check.sh."""
    sys.path.insert(0, HOST)
    from twig import capsule as C
    from twig.system import System
    S = System()
    try:
        tokens = {"ana": S.identity.add_user("ana", ["approver"]),
                  "omar": S.identity.add_user("omar", ["operator"]),
                  "vic": S.identity.add_user("vic", ["viewer"])}
        with open(EV, encoding="utf-8") as f:
            S.datasets.ingest("lab", EV, f.read())
        # SYNTHETIC received capsules, built from the same linux-sim evidence (a SIMULATION, not QNX)
        for exp, pub, loc in (("ab-kalman", "chennai-dev", {"label": "Chennai", "lat": 13.08, "lon": 80.27}),
                              ("ab-kalman", "anon-bench", None),
                              ("guard-pf", "berlin-lab", {"label": "Berlin", "lat": 52.52, "lon": 13.40})):
            c = C.build(EV, exp, publisher=pub, description="synthetic demo capsule from the linux-sim ledger",
                        location=loc)["capsule"]
            S.exchange.import_text(C.dumps_pretty(c), user=None, source={"kind": "file", "name": f"from-{pub}.json"})
    finally:
        S.engine.stop()
        S.store.close()
    path = os.path.join(home, "tokens.txt")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("".join(f"{k}\t{v}\n" for k, v in tokens.items()))
    return tokens


def call(base: str, method: str, path: str, token: str | None = None, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        with e:
            return e.code, json.loads(e.read() or b"{}")


def main() -> int:
    ap = argparse.ArgumentParser(description="TWIG console with a real experiment waiting for approval")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    ap.add_argument("--host", default=os.environ.get("TWIG_BIND", "127.0.0.1"),
                    help="address to listen on (the Docker image uses 0.0.0.0 inside the container)")
    ap.add_argument("--no-ask", action="store_true", help="start with no experiment waiting")
    a = ap.parse_args()

    home = os.path.join(ROOT, "results", "console-demo", datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(home, exist_ok=True)
    os.environ.update(TWIG_HOME=home, TWIG_DB=os.path.join(home, "twig.db"), TWIG_GITHUB_TOKEN="")
    base = f"http://127.0.0.1:{a.port}"
    try:
        call(base, "GET", "/api/health")
        sys.exit(f"port {a.port} is already serving: stop that server or pass --port")
    except (urllib.error.URLError, OSError):
        pass

    print("seeding a fresh store (users, the linux-sim ledger, 3 synthetic capsules) …", flush=True)
    tokens = seed(home)
    log = open(os.path.join(home, "server.log"), "w", encoding="utf-8")  # noqa: SIM115 - lives as long as the server
    srv = subprocess.Popen([sys.executable, "-m", "twig", "serve", "--sim", "1", "--host", a.host, "--port", str(a.port)],
                           cwd=HOST, stdout=log, stderr=subprocess.STDOUT)

    def stop():
        if srv.poll() is None:
            srv.terminate()          # the server shuts down cleanly on SIGTERM
            try:
                srv.wait(10)
            except subprocess.TimeoutExpired:
                srv.kill()
        log.close()

    def on_term(*_):
        # only raise: the handler can interrupt srv.wait() below, and a nested wait would block on its lock
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, on_term)
    try:
        for _ in range(100):
            try:
                if call(base, "GET", "/api/health")[0] == 200:
                    break
            except (urllib.error.URLError, OSError):
                time.sleep(0.2)
            if srv.poll() is not None:
                sys.exit(f"the server stopped: see {os.path.relpath(log.name, ROOT)}")
        else:
            sys.exit("the server did not answer within 20 s")

        waiting = None
        if not a.no_ask:
            code, r = call(base, "POST", "/api/intent", tokens["omar"], {"text": ASK, "channel": "text"})
            if code != 201:
                sys.exit(f"asking failed: {code} {r}")
            rid = r["run"]["id"]
            for _ in range(150):         # the planner runs; the run stops itself at the approval step
                code, r = call(base, "GET", f"/api/runs/{rid}", tokens["ana"])
                if r.get("run", {}).get("state") in ("waiting_approval", "failed", "cancelled", "succeeded"):
                    break
                time.sleep(0.2)
            state = r.get("run", {}).get("state")
            if state != "waiting_approval":
                sys.exit(f"the experiment did not stop at the approval (state {state}); see {os.path.relpath(log.name, ROOT)}")
            waiting = rid

        url = f"http://localhost:{a.port}/"
        rows = [
            ("Open", url + "  (landing page; Sign in is top right)"),
            ("", ""),
            ("ana  (approver)", tokens["ana"]),
            ("omar (operator)", tokens["omar"]),
            ("vic  (viewer)", tokens["vic"]),
            ("", ""),
            ("Waiting", f'"{ASK}" asked by omar, run {waiting}' if waiting else "nothing (--no-ask)"),
            ("", "sign in as ana -> Approvals -> read the plan -> Approve or Reject"),
            ("", "after Approve: the simulated target runs it, statistics give the verdict"),
            ("", ""),
            ("Target", "ONE SIMULATED target (target/sim, Linux): not QNX, labelled so"),
            ("Store", os.path.relpath(home, ROOT) + "  (tokens.txt, server.log)"),
        ]
        head = "TWIG console is running.  Tokens are passwords: paste them, never share them."
        w = max(len(k) for k, _ in rows) + 2
        lines = [k.ljust(w) + v for k, v in rows]
        width = max(len(x) for x in [head, *lines]) + 2
        bar = "─" * width
        print(f"\n┌{bar}┐\n│ {head.ljust(width - 2)} │\n├{bar}┤")
        for x in lines:
            print(f"│ {x.ljust(width - 2)} │")
        print(f"└{bar}┘\nCtrl-C stops it.", flush=True)
        srv.wait()
        return srv.returncode or 0
    except KeyboardInterrupt:
        print("\nstopping …")
        return 0
    finally:
        stop()


if __name__ == "__main__":
    sys.exit(main())
